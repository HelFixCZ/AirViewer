"""AirViewer – GUI (PySide6 + pyqtgraph)."""
from __future__ import annotations

import argparse
import dataclasses
import datetime as _dt
import functools
import os
import re
import sys
import time
from collections import deque

os.environ.setdefault("PYQTGRAPH_QT_LIB", "PySide6")

import numpy as np  # noqa: E402
import pyqtgraph as pg  # noqa: E402
from PySide6.QtCore import (  # noqa: E402
    QObject, QPointF, QRectF, QSettings, QSize, QStandardPaths, Qt, QTimer, QUrl, Signal,
)
from PySide6.QtGui import (  # noqa: E402
    QAction, QColor, QDesktopServices, QFont, QIcon, QImage, QKeySequence, QPainter, QPainterPath, QPen, QPixmap,
)
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
    QPushButton, QSpinBox, QSplitter, QToolButton, QVBoxLayout, QWidget,
)

from . import __version__  # noqa: E402
from .protocol import (  # noqa: E402
    NODATA, RANGE_PRESETS, DemoSource, LiveConfig, LiveSource, ReplaySource, Sink,
)

CUSTOM_RANGE_IDX = next(i for i, p in enumerate(RANGE_PRESETS) if p[1] == -1)

pg.setConfigOptions(imageAxisOrder="row-major", antialias=False)

PMIN, PMAX = -130.0, -10.0           # rozsah osy dBm (waveform / real-time)
POWER_LEVELS = (-120.0, -20.0)       # barevná škála waterfallu
PANEL_BG = "#262626"
HEADER_BG = "#353535"


# --------------------------------------------------------------------------- #
#  Barevné mapy a formátování
# --------------------------------------------------------------------------- #
def _lut(stops) -> np.ndarray:
    cmap = pg.ColorMap([s[0] for s in stops], [s[1] for s in stops])
    return cmap.getLookupTable(0.0, 1.0, 256, alpha=False).astype(np.uint8)


POWER_LUT = _lut([
    (0.00, (10, 10, 60)), (0.12, (20, 30, 170)), (0.25, (20, 80, 255)), (0.40, (0, 200, 240)),
    (0.52, (0, 210, 90)), (0.64, (120, 230, 0)), (0.74, (255, 240, 0)), (0.86, (255, 140, 0)),
    (1.00, (230, 0, 0)),
])
HITS_LUT = _lut([
    (0.00, (0, 0, 50)), (0.10, (0, 40, 200)), (0.28, (0, 170, 255)), (0.45, (0, 230, 160)),
    (0.60, (80, 230, 0)), (0.75, (255, 240, 0)), (0.88, (255, 130, 0)), (1.00, (230, 0, 0)),
])
HITS_LUT[0] = (0, 0, 0)

COL_CURRENT = QColor(255, 235, 0)
COL_AVERAGE = QColor(0, 190, 0)
COL_MAXIMUM = QColor(40, 60, 255)
COL_CHANNELS = QColor(70, 110, 115)


def nice_step(raw: float, integer: bool = False) -> float:
    if raw <= 0 or not np.isfinite(raw):
        return 1.0
    if integer and raw <= 1:
        return 1.0
    exp = 10 ** np.floor(np.log10(raw))
    for mult in ((1, 2, 5, 10) if integer else (1, 2, 2.5, 5, 10)):
        if mult * exp >= raw - 1e-12:
            return float(mult * exp)
    return float(10 * exp)


def decimals_for(step: float) -> int:
    for dec in range(4):
        if abs(round(step, dec) - step) < 1e-9:
            return dec
    return 4


def fmt_num(value: float, dec: int = 0) -> str:
    text = f"{value:,.{dec}f}"
    return text.replace(",", " ").replace(".", ",")


def range_to_mhz(lo: float, hi: float) -> tuple[float, float]:
    div = 1e6 if hi >= 1e8 else (1e3 if hi >= 1e5 else 1.0)
    return lo / div, hi / div


def channel_of(f_mhz: float) -> int | None:
    if 4900 <= f_mhz <= 6100:
        ch = (f_mhz - 5000) / 5
    elif 2400 <= f_mhz <= 2500:
        if abs(f_mhz - 2484) <= 2.5:
            return 14
        ch = (f_mhz - 2407) / 5
        if not 1 <= round(ch) <= 13:
            return None
    else:
        return None
    return int(round(ch)) if abs(ch - round(ch)) <= 0.3 else None


def channel_grid(f0: float, f1: float) -> tuple[list[float], float]:
    """Středy 20MHz kanálů pro překryv „Kanály“."""
    if 2300 <= f0 < 2600:
        return [c for c in (2412, 2437, 2462, 2484) if f0 <= c - 10 and c + 10 <= f1], 20.0
    anchor = 5180.0 if f0 >= 4800 else f0 + 10
    k0 = int(np.ceil((f0 + 10 - anchor) / 20))
    k1 = int(np.floor((f1 - 10 - anchor) / 20))
    return [anchor + 20 * k for k in range(k0, k1 + 1)], 20.0


# --------------------------------------------------------------------------- #
#  Data
# --------------------------------------------------------------------------- #
class SpectrumModel:
    def __init__(self, max_rows: int = 3000):
        self.max_rows = max_rows
        self.nodata = NODATA          # hodnota „bez dat“ – nezapočítává se
        self.reset()

    def reset(self) -> None:
        self.n = 0
        self.count = 0
        self.t_start = None
        self.current = self.avg = self.maxv = None

    def _alloc(self, n: int) -> None:
        self.n = n
        self.count = 0
        self.t_start = None
        self._sum = np.zeros(n, np.float64)
        self._cnt = np.zeros(n, np.int64)
        self.maxv = np.full(n, -np.inf, np.float32)
        self.rows = np.zeros((self.max_rows, n), np.float32)
        self.row_ts = np.zeros(self.max_rows)
        self.head = 0
        self.filled = 0
        self.hist = np.zeros((int(PMAX - PMIN), n), np.int32)
        self._cols = np.arange(n)

    def add(self, ts: float, vals: np.ndarray) -> None:
        if vals.size != self.n or self.count == 0:
            self._alloc(vals.size)
        if self.t_start is None:
            self.t_start = ts
        self.count += 1
        self.current = vals
        valid = vals > self.nodata
        self._sum += np.where(valid, vals, 0.0)
        self._cnt += valid
        self.avg = np.where(self._cnt > 0, self._sum / np.maximum(self._cnt, 1), self.nodata).astype(np.float32)
        np.maximum(self.maxv, vals, out=self.maxv)
        self.rows[self.head] = vals
        self.row_ts[self.head] = ts
        self.head = (self.head + 1) % self.max_rows
        self.filled = min(self.filled + 1, self.max_rows)
        idx = np.clip((vals - PMIN).astype(np.int32), 0, self.hist.shape[0] - 1)
        self.hist[idx[valid], self._cols[valid]] += 1

    def waterfall(self):
        if self.filled < self.max_rows:
            return self.rows[: self.filled], self.row_ts[: self.filled]
        h = self.head
        return (np.concatenate((self.rows[h:], self.rows[:h])),
                np.concatenate((self.row_ts[h:], self.row_ts[:h])))


# --------------------------------------------------------------------------- #
#  Most mezi pracovním vláknem a GUI
# --------------------------------------------------------------------------- #
class Bridge(QObject):
    status = Signal(int, str)
    device = Signal(int, str)
    devconfig = Signal(int, object)
    scan_range = Signal(int, float, float)
    frame = Signal(int, float, object, object)
    log = Signal(int, str)
    error = Signal(int, str)
    finished = Signal(int)


class BridgeSink(Sink):
    def __init__(self, bridge: Bridge, gen: int):
        self.b, self.g = bridge, gen

    def status(self, text): self.b.status.emit(self.g, text)
    def device(self, text): self.b.device.emit(self.g, text)
    def config(self, cfg): self.b.devconfig.emit(self.g, dict(cfg))
    def range(self, lo, hi): self.b.scan_range.emit(self.g, float(lo), float(hi))
    def frame(self, ts, nr, values): self.b.frame.emit(self.g, float(ts), nr, values)
    def log(self, text): self.b.log.emit(self.g, text)
    def error(self, text): self.b.error.emit(self.g, text)
    def finished(self): self.b.finished.emit(self.g)


# --------------------------------------------------------------------------- #
#  Grafické prvky
# --------------------------------------------------------------------------- #
class NiceAxis(pg.AxisItem):
    """Osa s „hezkými“ kroky (1-2-2,5-5) a českým formátem čísel."""

    def __init__(self, orientation, px: int = 70, **kw):
        super().__init__(orientation, **kw)
        self._px = px
        self.enableAutoSIPrefix(False)

    def tickSpacing(self, minVal, maxVal, size):
        span = maxVal - minVal
        if span <= 0 or size <= 0:
            return super().tickSpacing(minVal, maxVal, size)
        return [(nice_step(span * self._px / size), 0)]

    def tickStrings(self, values, scale, spacing):
        dec = decimals_for(spacing)
        return [fmt_num(v * scale, dec) for v in values]


def make_plot(ylabel: str, ypx: int) -> pg.PlotWidget:
    pw = pg.PlotWidget(background=PANEL_BG,
                       axisItems={"bottom": NiceAxis("bottom", 72), "left": NiceAxis("left", ypx)})
    pi = pw.getPlotItem()
    pi.setMenuEnabled(False)
    pi.hideButtons()
    vb = pi.getViewBox()
    vb.setBackgroundColor("k")
    vb.setMouseEnabled(x=True, y=False)
    vb.enableAutoRange(enable=False)
    pi.showGrid(x=True, y=True, alpha=0.22)
    for name in ("left", "bottom"):
        ax = pi.getAxis(name)
        ax.setTextPen("#e6e6e6")
        ax.setPen("#8a8a8a")
    pi.getAxis("left").setWidth(66)
    pi.setLabel("bottom", "MHz", color="#e6e6e6")
    pi.setLabel("left", ylabel, color="#e6e6e6")
    return pw


class ColorScale(QWidget):
    def __init__(self, title: str, lut: np.ndarray, vmin: float, vmax: float, parent=None,
                 integer: bool = False):
        super().__init__(parent)
        self.title, self.vmin, self.vmax, self.integer = title, vmin, vmax, integer
        arr = np.ascontiguousarray(lut[:, :3])
        self._bytes = arr.tobytes()
        self._img = QImage(self._bytes, arr.shape[0], 1, arr.shape[0] * 3, QImage.Format.Format_RGB888)
        font = self.font()
        font.setPointSizeF(8)
        self.setFont(font)
        self.setFixedHeight(30)
        self.setMinimumWidth(320)

    def sizeHint(self):
        return QSize(360, 30)

    def set_range(self, vmin: float, vmax: float) -> None:
        if (vmin, vmax) != (self.vmin, self.vmax):
            self.vmin, self.vmax = vmin, vmax
            self.update()

    def paintEvent(self, _ev):
        p = QPainter(self)
        fm = p.fontMetrics()
        tw = fm.horizontalAdvance(self.title) + 8
        bar = QRectF(tw, 4, max(20, self.width() - tw - 14), 9)
        p.setPen(QColor(230, 230, 230))
        p.drawText(QRectF(0, 0, tw, bar.bottom() + 4), Qt.AlignmentFlag.AlignVCenter, self.title)
        p.drawImage(bar, self._img)
        p.setPen(QColor(140, 140, 140))
        p.drawRect(bar)
        span = self.vmax - self.vmin
        if span <= 0:
            return
        step = nice_step(span / 7, self.integer)
        dec = decimals_for(step)
        v = np.ceil(self.vmin / step) * step
        p.setPen(QColor(215, 215, 215))
        while v <= self.vmax + 1e-9:
            x = bar.left() + (v - self.vmin) / span * bar.width()
            p.drawLine(QPointF(x, bar.bottom()), QPointF(x, bar.bottom() + 3))
            label = fmt_num(v, dec)
            p.drawText(QPointF(x - fm.horizontalAdvance(label) / 2, bar.bottom() + 3 + fm.ascent()), label)
            v += step


class SeriesLegend(QWidget):
    toggled = Signal(int, bool)

    def __init__(self, items, parent=None):
        super().__init__(parent)
        self.items = items                     # (druh "line"/"box", barva, text)
        self.visible = [True] * len(items)
        self._rects: list[QRectF] = []
        font = self.font()
        font.setPointSizeF(8)
        self.setFont(font)
        self.setFixedHeight(22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Kliknutím křivku skryješ / zobrazíš")

    def sizeHint(self):
        fm = self.fontMetrics()
        return QSize(sum(fm.horizontalAdvance(t) + 32 for _, _, t in self.items), 22)

    def paintEvent(self, _ev):
        p = QPainter(self)
        fm = p.fontMetrics()
        h = self.height()
        x = 0.0
        self._rects = []
        for i, (kind, col, text) in enumerate(self.items):
            c = QColor(col) if self.visible[i] else QColor(95, 95, 95)
            if kind == "line":
                p.setPen(QPen(c, 2))
                p.drawLine(QPointF(x, h / 2), QPointF(x + 14, h / 2))
            else:
                p.fillRect(QRectF(x + 1, h / 2 - 5, 12, 10), c)
            p.setPen(QColor(230, 230, 230) if self.visible[i] else QColor(120, 120, 120))
            tw = fm.horizontalAdvance(text)
            p.drawText(QRectF(x + 18, 0, tw + 2, h), Qt.AlignmentFlag.AlignVCenter, text)
            self._rects.append(QRectF(x, 0, tw + 20, h))
            x += tw + 32

    def mousePressEvent(self, ev):
        for i, rect in enumerate(self._rects):
            if rect.contains(ev.position()):
                self.visible[i] = not self.visible[i]
                self.update()
                self.toggled.emit(i, self.visible[i])
                return


class RangeSpin(QDoubleSpinBox):
    """Pole frekvence, Enter = použít."""
    returnPressed = Signal()

    def keyPressEvent(self, ev):
        super().keyPressEvent(ev)
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.returnPressed.emit()


class Panel(QFrame):
    def __init__(self, title: str, right: QWidget, plot: QWidget):
        super().__init__()
        self.setObjectName("panel")
        header = QWidget()
        header.setObjectName("panelHeader")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(8, 2, 8, 2)
        lbl = QLabel(title)
        lbl.setObjectName("panelTitle")
        hl.addWidget(lbl)
        hl.addStretch(1)
        hl.addWidget(right)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(header)
        lay.addWidget(plot, 1)


def make_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(icon_pixmap(size))
    return icon


def icon_pixmap(size: int) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = float(size)
    frame = QRectF(s * 0.03, s * 0.03, s * 0.94, s * 0.94)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(16, 20, 32))
    p.drawRoundedRect(frame, s * 0.18, s * 0.18)
    # mini waterfall
    cols, rows = 12, 4
    x0, y0, w, h = s * 0.14, s * 0.13, s * 0.72, s * 0.30
    peak = np.array([0.15, 0.2, 0.25, 0.3, 0.35, 0.55, 0.85, 1.0, 0.7, 0.35, 0.2, 0.15])
    for r in range(rows):
        for c in range(cols):
            v = float(np.clip(peak[c] * (0.75 + 0.25 * ((r + c) % 3) / 2), 0, 1))
            rgb = POWER_LUT[int(v * 255)]
            p.setBrush(QColor(int(rgb[0]), int(rgb[1]), int(rgb[2])))
            p.drawRect(QRectF(x0 + c * w / cols, y0 + r * h / rows, w / cols + 0.5, h / rows + 0.5))
    # spektrum
    base = s * 0.86
    xs = np.linspace(s * 0.14, s * 0.86, 40)
    ys = base - s * (0.06 + 0.04 * np.sin(np.linspace(0, 9, 40)) ** 2
                     + 0.32 * np.exp(-((np.linspace(0, 1, 40) - 0.62) / 0.07) ** 2))
    path = QPainterPath(QPointF(xs[0], base))
    for x, y in zip(xs, ys):
        path.lineTo(QPointF(x, y))
    path.lineTo(QPointF(xs[-1], base))
    path.closeSubpath()
    p.setBrush(QColor(0, 170, 0))
    p.drawPath(path)
    line = QPainterPath(QPointF(xs[0], ys[0] - s * 0.03))
    for x, y in zip(xs[1:], ys[1:]):
        line.lineTo(QPointF(x, y - s * 0.03))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(COL_CURRENT, max(1.0, s * 0.025)))
    p.drawPath(line)
    p.end()
    return pm


# --------------------------------------------------------------------------- #
#  Dialogy
# --------------------------------------------------------------------------- #
def parse_host(text: str) -> tuple[str, int, str | None]:
    t = text.strip()
    scheme = None
    m = re.match(r"^(https?)://", t, re.I)
    if m:
        scheme = m.group(1).lower()
        t = t[m.end():]
    t = t.split("/")[0].strip()
    port = 0
    if t.count(":") == 1:
        host, p = t.split(":")
        if p.isdigit():
            t, port = host, int(p)
    return t, port, scheme


def default_record_dir() -> str:
    docs = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    return os.path.join(docs or os.path.expanduser("~"), "AirViewer")


def default_log_dir() -> str:
    return os.path.join(default_record_dir(), "logs")


REPLAY_SPEEDS = [("1× (reálný čas)", 1.0), ("2×", 2.0), ("5×", 5.0), ("10×", 10.0),
                 ("50×", 50.0), ("Co nejrychleji", 0.0)]


def ask_replay(parent) -> tuple[str, float] | None:
    settings = QSettings("AirViewer", "AirViewer")
    start = settings.value("replay_dir", default_record_dir())
    path, _ = QFileDialog.getOpenFileName(parent, "Přehrát záznam", start,
                                          "Záznamy airView (*.dat *.txt *.log);;Všechny soubory (*)")
    if not path:
        return None
    settings.setValue("replay_dir", os.path.dirname(path))
    label, ok = QInputDialog.getItem(parent, "Rychlost přehrávání", "Rychlost:",
                                     [s[0] for s in REPLAY_SPEEDS], 3, False)
    if not ok:
        return None
    return path, dict(REPLAY_SPEEDS)[label]


class ConnectDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Připojení k zařízení – AirViewer")
        self.setWindowIcon(make_icon())
        self.s = QSettings("AirViewer", "AirViewer")
        self.kind: str | None = None
        self.arg = None
        s = self.s
        remember = s.value("remember", False, type=bool)

        title = QLabel("Připojení k zařízení Ubiquiti airMAX")
        f = title.font()
        f.setPointSizeF(f.pointSizeF() + 3)
        f.setBold(True)
        title.setFont(f)

        self.ed_host = QLineEdit(s.value("host", "192.168.1.20"))
        self.ed_host.setPlaceholderText("např. 192.168.1.20")
        self.ed_user = QLineEdit(s.value("user", "ubnt"))
        self.ed_pass = QLineEdit(s.value("password", "") if remember else "")
        self.ed_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self.cb_remember = QCheckBox("Zapamatovat heslo")
        self.cb_remember.setToolTip("Heslo se uloží nešifrovaně do registru Windows (HKCU\\Software\\AirViewer).")
        self.cb_remember.setChecked(remember)

        self._updating = False
        self.cmb_range = QComboBox()
        for label, _, _ in RANGE_PRESETS:
            self.cmb_range.addItem(label)
        self.sp_lo = QDoubleSpinBox()
        self.sp_hi = QDoubleSpinBox()
        for sp, key, default in ((self.sp_lo, "range_lo", 5470.0), (self.sp_hi, "range_hi", 5725.0)):
            sp.setRange(100, 7000)
            sp.setDecimals(0)
            sp.setSuffix(" MHz")
            sp.setValue(s.value(key, default, type=float))
            sp.valueChanged.connect(self._range_edited)
        self.custom_row = QWidget()
        cr = QHBoxLayout(self.custom_row)
        cr.setContentsMargins(0, 0, 0, 0)
        cr.addWidget(QLabel("Od"))
        cr.addWidget(self.sp_lo)
        cr.addWidget(QLabel("Do"))
        cr.addWidget(self.sp_hi)
        cr.addStretch(1)
        self.cmb_range.currentIndexChanged.connect(self._preset_changed)
        self.cmb_range.setCurrentIndex(min(s.value("range_idx", 0, type=int), len(RANGE_PRESETS) - 1))
        self._preset_changed(self.cmb_range.currentIndex())

        form = QFormLayout()
        form.addRow("Adresa zařízení:", self.ed_host)
        form.addRow("Uživatel:", self.ed_user)
        form.addRow("Heslo:", self.ed_pass)
        form.addRow("", self.cb_remember)
        form.addRow("Frekvenční rozsah:", self.cmb_range)
        form.addRow("", self.custom_row)
        hint = QLabel("Čím menší rozsah, tím rychleji se grafy obnovují. Rozsah lze měnit i za běhu.")
        hint.setStyleSheet("color:#707070;")
        hint.setWordWrap(True)
        form.addRow("", hint)

        # --- rozšířené ---
        self.btn_adv = QToolButton()
        self.btn_adv.setText("Rozšířené nastavení")
        self.btn_adv.setCheckable(True)
        self.btn_adv.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_adv.setAutoRaise(True)
        self.btn_adv.toggled.connect(self._toggle_adv)
        self.adv = QWidget()
        af = QFormLayout(self.adv)
        af.setContentsMargins(16, 0, 0, 0)
        self.cmb_scheme = QComboBox()
        self.cmb_scheme.addItems(["Automaticky (HTTPS, pak HTTP)", "HTTPS", "HTTP"])
        self.cmb_scheme.setCurrentIndex(s.value("scheme_idx", 0, type=int))
        self.sp_webport = QSpinBox()
        self.sp_webport.setRange(0, 65535)
        self.sp_webport.setSpecialValueText("výchozí")
        self.sp_webport.setValue(s.value("web_port", 0, type=int))
        web_row = QWidget()
        wr = QHBoxLayout(web_row)
        wr.setContentsMargins(0, 0, 0, 0)
        wr.addWidget(self.cmb_scheme, 1)
        wr.addWidget(QLabel("port"))
        wr.addWidget(self.sp_webport)
        self.sp_avport = QSpinBox()
        self.sp_avport.setRange(1, 65535)
        self.sp_avport.setValue(s.value("av_port", 18888, type=int))
        self.sp_timeout = QSpinBox()
        self.sp_timeout.setRange(5, 300)
        self.sp_timeout.setSuffix(" s")
        self.sp_timeout.setValue(s.value("start_timeout", 90, type=int))
        self.sp_timeout.setToolTip("Po přepnutí do airView bývá zařízení chvíli nedostupné. "
                                   "Zařízení samo čeká na klienta asi 90 s, pak se vrátí do běžného režimu.")
        self.cb_skip = QCheckBox("airView už na zařízení běží – nepřihlašovat se přes web")
        self.cb_skip.setChecked(s.value("skip_login", False, type=bool))
        self.cb_record = QCheckBox("Nahrávat data do složky:")
        self.cb_record.setChecked(s.value("record", False, type=bool))
        self.ed_recdir = QLineEdit(s.value("record_dir", default_record_dir()))
        btn_browse = QToolButton()
        btn_browse.setText("…")
        btn_browse.clicked.connect(self._browse_dir)
        rec_row = QWidget()
        rr = QHBoxLayout(rec_row)
        rr.setContentsMargins(0, 0, 0, 0)
        rr.addWidget(self.ed_recdir, 1)
        rr.addWidget(btn_browse)
        af.addRow("Webové rozhraní:", web_row)
        af.addRow("Port airView:", self.sp_avport)
        af.addRow("Čekat na start airView:", self.sp_timeout)
        af.addRow("", self.cb_skip)
        af.addRow(self.cb_record, rec_row)
        self.cb_debug = QCheckBox("Ukládat ladicí log – vše, co zařízení pošle (Dokumenty\\AirViewer\\logs)")
        self.cb_debug.setChecked(s.value("debug_log", True, type=bool))
        self.cb_debug.setToolTip("Každé připojení = jeden soubor. Hodí se pro analýzu, když něco nefunguje.")
        af.addRow("", self.cb_debug)

        note = QLabel("Během skenování zařízení přeruší bezdrátový provoz (klienti se odpojí). "
                      "Po odpojení AirVieweru se zařízení obvykle do ~10 s vrátí do běžného provozu.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#7a5a00; background:#fff6d5; border:1px solid #e8d48a; padding:6px;")

        btn_demo = QPushButton("Demo")
        btn_demo.setToolTip("Simulovaná data bez zařízení")
        btn_demo.clicked.connect(self._demo)
        btn_replay = QPushButton("Přehrát záznam…")
        btn_replay.clicked.connect(self._replay)
        btn_cancel = QPushButton("Zrušit")
        btn_cancel.clicked.connect(self.reject)
        self.btn_connect = QPushButton("Připojit")
        self.btn_connect.setDefault(True)
        self.btn_connect.clicked.connect(self._connect)
        buttons = QHBoxLayout()
        buttons.addWidget(btn_demo)
        buttons.addWidget(btn_replay)
        buttons.addStretch(1)
        buttons.addWidget(btn_cancel)
        buttons.addWidget(self.btn_connect)

        lay = QVBoxLayout(self)
        lay.addWidget(title)
        lay.addSpacing(6)
        lay.addLayout(form)
        lay.addWidget(self.btn_adv)
        lay.addWidget(self.adv)
        lay.addWidget(note)
        lay.addSpacing(4)
        lay.addLayout(buttons)

        adv_open = s.value("adv_open", False, type=bool)
        self.btn_adv.setChecked(adv_open)
        self._toggle_adv(adv_open)
        self.setMinimumWidth(500)
        (self.ed_pass if self.ed_host.text() and not self.ed_pass.text() else self.ed_host).setFocus()

    def _preset_changed(self, idx: int):
        _, lo, hi = RANGE_PRESETS[idx]
        whole = lo is None
        self.sp_lo.setEnabled(not whole)
        self.sp_hi.setEnabled(not whole)
        self.custom_row.setToolTip("Rozsah se zjistí ze zařízení (min. – max.)" if whole else "")
        if lo not in (None, -1):
            self._updating = True
            self.sp_lo.setValue(lo)
            self.sp_hi.setValue(hi)
            self._updating = False

    def _range_edited(self, _value):
        if not self._updating and RANGE_PRESETS[self.cmb_range.currentIndex()][1] not in (None, -1):
            self.cmb_range.setCurrentIndex(CUSTOM_RANGE_IDX)

    def _toggle_adv(self, on: bool):
        self.btn_adv.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.adv.setVisible(on)
        self.adjustSize()

    def _browse_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Složka pro záznamy", self.ed_recdir.text())
        if d:
            self.ed_recdir.setText(d)

    def _demo(self):
        self.kind, self.arg = "demo", None
        self.accept()

    def _replay(self):
        res = ask_replay(self)
        if res:
            self.kind, self.arg = "replay", res
            self.accept()

    def _connect(self):
        host, port, scheme = parse_host(self.ed_host.text())
        if not host:
            QMessageBox.warning(self, "AirViewer", "Zadej IP adresu nebo jméno zařízení.")
            self.ed_host.setFocus()
            return
        _, lo, hi = RANGE_PRESETS[self.cmb_range.currentIndex()]
        if lo is not None:
            lo, hi = self.sp_lo.value(), self.sp_hi.value()
            if hi - lo < 1:
                QMessageBox.warning(self, "AirViewer", "Konec rozsahu musí být větší než začátek.")
                return
        rng = None if lo is None else (float(lo), float(hi))
        scheme_idx = self.cmb_scheme.currentIndex()
        if scheme is None:
            scheme = ("auto", "https", "http")[scheme_idx]
        record_dir = self.ed_recdir.text().strip() if self.cb_record.isChecked() else ""
        cfg = LiveConfig(
            host=host,
            username=self.ed_user.text().strip(),
            password=self.ed_pass.text(),
            scheme=scheme,
            web_port=port or self.sp_webport.value(),
            airview_port=self.sp_avport.value(),
            range_mhz=rng,
            start_timeout=float(self.sp_timeout.value()),
            skip_login=self.cb_skip.isChecked(),
            record_path=record_dir,
            debug_path=default_log_dir() if self.cb_debug.isChecked() else "",
        )
        s = self.s
        s.setValue("host", self.ed_host.text().strip())
        s.setValue("user", cfg.username)
        s.setValue("remember", self.cb_remember.isChecked())
        if self.cb_remember.isChecked():
            s.setValue("password", cfg.password)
        else:
            s.remove("password")
        s.setValue("range_idx", self.cmb_range.currentIndex())
        s.setValue("range_lo", self.sp_lo.value())
        s.setValue("range_hi", self.sp_hi.value())
        s.setValue("scheme_idx", scheme_idx)
        s.setValue("web_port", self.sp_webport.value())
        s.setValue("av_port", self.sp_avport.value())
        s.setValue("start_timeout", self.sp_timeout.value())
        s.setValue("skip_login", self.cb_skip.isChecked())
        s.setValue("record", self.cb_record.isChecked())
        s.setValue("debug_log", self.cb_debug.isChecked())
        s.setValue("record_dir", self.ed_recdir.text().strip())
        s.setValue("adv_open", self.btn_adv.isChecked())
        self.kind, self.arg = "live", cfg
        self.accept()


class LogDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Log komunikace – AirViewer")
        self.resize(820, 420)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setMaximumBlockCount(5000)
        self.text.setFont(QFont("Consolas", 9))
        btn_copy = QPushButton("Kopírovat vše")
        btn_copy.clicked.connect(lambda: QApplication.clipboard().setText(self.text.toPlainText()))
        btn_clear = QPushButton("Vymazat")
        btn_clear.clicked.connect(self.text.clear)
        btn_close = QPushButton("Zavřít")
        btn_close.clicked.connect(self.hide)
        row = QHBoxLayout()
        row.addWidget(btn_copy)
        row.addWidget(btn_clear)
        row.addStretch(1)
        row.addWidget(btn_close)
        lay = QVBoxLayout(self)
        lay.addWidget(self.text)
        lay.addLayout(row)

    def append(self, text: str) -> None:
        stamp = _dt.datetime.now().strftime("%H:%M:%S")
        self.text.appendPlainText(f"[{stamp}] {text}")


# --------------------------------------------------------------------------- #
#  Hlavní okno
# --------------------------------------------------------------------------- #
STYLE = f"""
#infobar {{ background:#ececec; border-bottom:1px solid #c8c8c8; }}
#infobar QLabel {{ color:#202020; }}
#panel {{ background:{PANEL_BG}; border-top:1px solid #4a4a4a; }}
#panelHeader {{ background:{HEADER_BG}; }}
#panelTitle {{ color:#ffffff; font-weight:bold; }}
QSplitter::handle {{ background:#5a5a5a; }}
"""


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AirViewer – spektrální analyzátor airView")
        self.setWindowIcon(make_icon())
        self.resize(1280, 900)
        self.setStyleSheet(STYLE)

        self.bridge = Bridge(self)
        self.bridge.status.connect(self._on_status)
        self.bridge.device.connect(self._on_device)
        self.bridge.devconfig.connect(self._on_config)
        self.bridge.scan_range.connect(self._on_range)
        self.bridge.frame.connect(self._on_frame)
        self.bridge.log.connect(self._on_log)
        self.bridge.error.connect(self._on_error)
        self.bridge.finished.connect(self._on_finished)

        self.gen = 0
        self.source = None
        self.last_conn = None
        self.model = SpectrumModel()
        self.range_mhz: tuple[float, float] | None = None
        self.devcfg: dict = {}
        self._ch_freqs = self._ch_nums = None
        self.frame_times: deque[float] = deque(maxlen=40)
        self.dirty = False
        self.log_dialog = LogDialog(self)

        self._build_ui()
        self._build_menu()

        self.render_timer = QTimer(self)
        self.render_timer.timeout.connect(self._render)
        self.render_timer.start(100)
        self.fps_timer = QTimer(self)
        self.fps_timer.timeout.connect(self._update_fps)
        self.fps_timer.start(1000)

        st = QSettings("AirViewer", "AirViewer")
        if st.value("geometry"):
            self.restoreGeometry(st.value("geometry"))
        if st.value("splitter"):
            self.splitter.restoreState(st.value("splitter"))

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        central = QWidget()
        v = QVBoxLayout(central)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        bar = QFrame()
        bar.setObjectName("infobar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(8, 3, 6, 3)
        self.lbl_device = QLabel("Zařízení: nepřipojeno")
        self.lbl_frames = QLabel("Snímků: 0")
        self.lbl_fps = QLabel("FPS: 0,0")
        for i, w in enumerate((self.lbl_device, self.lbl_frames, self.lbl_fps)):
            if i:
                sep = QFrame()
                sep.setFrameShape(QFrame.Shape.VLine)
                sep.setStyleSheet("color:#b0b0b0;")
                h.addWidget(sep)
            h.addWidget(w)

        # výběr rozsahu od – do (lze měnit za běhu)
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.VLine)
        sep.setStyleSheet("color:#b0b0b0;")
        h.addWidget(sep)
        self.range_box = QWidget()
        rl = QHBoxLayout(self.range_box)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(4)
        rl.addWidget(QLabel("Rozsah od"))
        self.sp_from = RangeSpin()
        self.sp_to = RangeSpin()
        for sp in (self.sp_from, self.sp_to):
            sp.returnPressed.connect(lambda: self.apply_range())
            sp.setRange(100, 7000)
            sp.setDecimals(0)
            sp.setSuffix(" MHz")
            sp.setKeyboardTracking(False)
            sp.setMinimumWidth(92)
        self.sp_from.setValue(4920)
        self.sp_to.setValue(6100)
        rl.addWidget(self.sp_from)
        rl.addWidget(QLabel("do"))
        rl.addWidget(self.sp_to)
        self.btn_apply = QPushButton("Použít")
        self.btn_apply.setToolTip("Přepne skenování na zadaný rozsah (Enter v poli rozsahu)")
        self.btn_apply.clicked.connect(lambda: self.apply_range())
        rl.addWidget(self.btn_apply)
        self.menu_presets = QMenu(self)
        btn_presets = QToolButton()
        btn_presets.setText("Předvolby")
        btn_presets.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        btn_presets.setMenu(self.menu_presets)
        rl.addWidget(btn_presets)
        self._build_presets({})
        self.range_box.setEnabled(False)
        h.addWidget(self.range_box)

        h.addStretch(1)
        self.btn_reset = QPushButton("Vymazat data")
        self.btn_reset.setToolTip("Vynuluje waterfall, histogram, průměr i maximum")
        self.btn_reset.clicked.connect(self.reset_data)
        h.addWidget(self.btn_reset)
        v.addWidget(bar)

        # Waterfall
        self.pw_wf = make_plot("Uplynulý čas (min)", 28)
        self.img_wf = pg.ImageItem(autoDownsample=True)
        self.pw_wf.addItem(self.img_wf)
        # Waveform (histogram)
        self.pw_hist = make_plot("Úroveň (dBm)", 34)
        self.img_hist = pg.ImageItem()
        self.pw_hist.addItem(self.img_hist)
        # Real-time
        self.pw_rt = make_plot("Úroveň (dBm)", 34)
        self.c_chan = pg.PlotDataItem(pen=None, fillLevel=PMIN, brush=pg.mkBrush(COL_CHANNELS))
        self.c_avg = pg.PlotDataItem(pen=pg.mkPen(COL_AVERAGE, width=1), fillLevel=PMIN,
                                     brush=pg.mkBrush(COL_AVERAGE))
        self.c_cur = pg.PlotDataItem(pen=pg.mkPen(COL_CURRENT, width=1))
        self.c_max = pg.PlotDataItem(pen=pg.mkPen(COL_MAXIMUM, width=1.5))
        self.series = [self.c_cur, self.c_avg, self.c_max, self.c_chan]
        for z, item in ((0, self.c_chan), (1, self.c_avg), (2, self.c_cur), (3, self.c_max)):
            item.setZValue(z)
            self.pw_rt.addItem(item)

        for pw in (self.pw_hist, self.pw_rt):
            vb = pw.getPlotItem().getViewBox()
            vb.setYRange(PMIN, PMAX, padding=0)
        self.pw_hist.setXLink(self.pw_wf)
        self.pw_rt.setXLink(self.pw_wf)
        self.pw_wf.getPlotItem().getViewBox().setYRange(0, 1, padding=0)
        self._set_x_range(4900, 6100)

        self.plots = {"wf": self.pw_wf, "hist": self.pw_hist, "rt": self.pw_rt}
        self.vlines = {}
        for key, pw in self.plots.items():
            line = pg.InfiniteLine(angle=90, movable=False,
                                   pen=pg.mkPen(255, 255, 255, 150, style=Qt.PenStyle.DashLine))
            line.setZValue(10)
            line.hide()
            pw.addItem(line, ignoreBounds=True)
            self.vlines[key] = line
            pw.scene().sigMouseMoved.connect(functools.partial(self._on_mouse, key))
            pw.scene().sigMouseClicked.connect(self._on_click)

        self.scale_power = ColorScale("Výkon (dBm):", POWER_LUT, *POWER_LEVELS)
        self.scale_hits = ColorScale("Počet zásahů:", HITS_LUT, 0, 10, integer=True)
        self.legend_rt = SeriesLegend([("line", COL_CURRENT, "Aktuální"), ("box", COL_AVERAGE, "Průměr"),
                                       ("line", COL_MAXIMUM, "Maximum"), ("box", COL_CHANNELS, "Kanály")])
        self.legend_rt.toggled.connect(lambda i, on: self.series[i].setVisible(on))

        self.panels = [
            Panel("Waterfall View", self.scale_power, self.pw_wf),
            Panel("Waveform View", self.scale_hits, self.pw_hist),
            Panel("Real-time View", self.legend_rt, self.pw_rt),
        ]
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(3)
        for p in self.panels:
            self.splitter.addWidget(p)
        self.splitter.setSizes([1000, 1000, 1000])
        v.addWidget(self.splitter, 1)
        self.setCentralWidget(central)

        self.lbl_hover = QLabel("")
        self.statusBar().addPermanentWidget(self.lbl_hover)
        self.statusBar().showMessage("Nepřipojeno")

    def _build_menu(self):
        mb = self.menuBar()
        m_file = mb.addMenu("&Soubor")
        self._act(m_file, "&Připojit…", self.open_connect_dialog, "Ctrl+N")
        self._act(m_file, "Připojit &znovu", self.reconnect, "F5")
        self._act(m_file, "&Odpojit", self.disconnect_source, "Ctrl+D")
        m_file.addSeparator()
        self._act(m_file, "&Demo (simulovaná data)", lambda: self.start("demo", None))
        self._act(m_file, "Přehrát &záznam…", self._menu_replay, "Ctrl+O")
        self._act(m_file, "Otevřít složku s &ladicími logy", self.open_log_dir)
        m_file.addSeparator()
        self._act(m_file, "&Uložit obrázek…", self.save_png_dialog, "Ctrl+S")
        m_file.addSeparator()
        self._act(m_file, "&Konec", self.close, "Ctrl+Q")

        m_view = mb.addMenu("&Zobrazení")
        for panel in self.panels:
            title = panel.findChild(QLabel, "panelTitle").text()
            act = QAction(title, self, checkable=True, checked=True)
            act.toggled.connect(panel.setVisible)
            m_view.addAction(act)
        m_view.addSeparator()
        self._act(m_view, "&Obnovit přiblížení", self.reset_zoom, "Ctrl+0")
        self._act(m_view, "&Vymazat data", self.reset_data, "Ctrl+R")
        m_view.addSeparator()
        self._act(m_view, "&Log komunikace…", self.show_log, "Ctrl+L")

        m_help = mb.addMenu("&Nápověda")
        self._act(m_help, "&Ovládání", self._help)
        self._act(m_help, "&O aplikaci", self._about)

    def _act(self, menu, text, slot, shortcut=None):
        act = QAction(text, self)
        if shortcut:
            act.setShortcut(QKeySequence(shortcut))
        act.triggered.connect(slot)
        menu.addAction(act)
        return act

    # ------------------------------------------------------------ zdroje
    def open_connect_dialog(self) -> bool:
        dlg = ConnectDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.kind:
            return False
        self.start(dlg.kind, dlg.arg)
        return True

    def _menu_replay(self):
        res = ask_replay(self)
        if res:
            self.start("replay", res)

    def reconnect(self):
        if self.last_conn:
            self.start(*self.last_conn)
        else:
            self.open_connect_dialog()

    def start(self, kind: str, arg) -> None:
        self.stop_source()
        self.gen += 1
        sink = BridgeSink(self.bridge, self.gen)
        self.last_conn = (kind, arg)
        self.range_mhz = None
        self.reset_data()
        self.lbl_device.setText("Zařízení: …")
        if kind == "live":
            cfg: LiveConfig = arg
            stem = f"{re.sub(r'[^0-9A-Za-z.-]', '_', cfg.host)}-{_dt.datetime.now():%Y%m%d-%H%M%S}"
            notes = []
            for field, prefix, ext in (("record_path", "airview", "dat"), ("debug_path", "airviewer", "log")):
                folder = getattr(cfg, field)
                if not folder:
                    continue
                try:
                    os.makedirs(folder, exist_ok=True)
                    path = os.path.join(folder, f"{prefix}-{stem}.{ext}")
                    open(path, "a").close()
                except OSError as exc:
                    notes.append(f"Soubor ve složce {folder} nelze vytvořit: {exc}")
                    path = ""
                cfg = dataclasses.replace(cfg, **{field: path})
            src = LiveSource(sink, cfg)
            self.log_dialog.append(f"=== Připojuji k {cfg.host} ===")
            if cfg.debug_path:
                self.log_dialog.append(f"Ladicí log (vše od zařízení): {cfg.debug_path}")
            for note in notes:
                self.log_dialog.append(note)
        elif kind == "demo":
            src = DemoSource(sink)
            self.log_dialog.append("=== Demo ===")
        else:
            path, speed = arg
            src = ReplaySource(sink, path, speed)
            self.log_dialog.append(f"=== Přehrávám {path} ===")
        self.devcfg = {}
        self._ch_freqs = self._ch_nums = None
        self.model.nodata = NODATA
        self._build_presets({})
        self.range_box.setEnabled(src.supports_range)
        self.source = src
        src.start()

    def stop_source(self) -> None:
        if self.source:
            src, self.source = self.source, None
            src.stop()
            src.join(1.5)
        self.gen += 1          # signály starého zdroje se ignorují
        self.range_box.setEnabled(False)

    def disconnect_source(self):
        if self.source:
            self.stop_source()
            self.statusBar().showMessage("Odpojeno")
            self.log_dialog.append("Odpojeno uživatelem")

    # ------------------------------------------------------------ signály
    def _on_status(self, gen, text):
        if gen == self.gen:
            self.statusBar().showMessage(text)

    def _on_device(self, gen, text):
        if gen == self.gen:
            self.lbl_device.setText(f"Zařízení: {text}")
            self.setWindowTitle(f"AirViewer – {text}")

    def _on_range(self, gen, lo, hi):
        if gen != self.gen:
            return
        rng = range_to_mhz(lo, hi)
        if self.range_mhz == rng:
            return
        if self.range_mhz is not None:
            self.reset_data()
        self.range_mhz = rng
        self.log_dialog.append(f"Rozsah skenování: {fmt_num(rng[0], 1)} – {fmt_num(rng[1], 1)} MHz")
        for pw in self.plots.values():
            pw.getPlotItem().getViewBox().setLimits(xMin=rng[0], xMax=rng[1], minXRange=1.0)
        self._set_x_range(*rng)
        self._set_range_fields(*rng)

    def _on_config(self, gen, cfg):
        if gen != self.gen:
            return
        self.devcfg = cfg
        self.model.nodata = cfg.get("nodata", NODATA)
        if cfg.get("channels"):
            self._ch_freqs = np.array([c[1] for c in cfg["channels"]], float)
            self._ch_nums = [c[0] for c in cfg["channels"]]
        if "min_mhz" in cfg:
            for sp in (self.sp_from, self.sp_to):
                sp.setRange(cfg["min_mhz"], cfg["max_mhz"])
        self._build_presets(cfg)

    # ------------------------------------------------------------ rozsah
    def _set_range_fields(self, lo, hi):
        for sp, v in ((self.sp_from, lo), (self.sp_to, hi)):
            sp.blockSignals(True)
            sp.setValue(v)
            sp.blockSignals(False)

    def _build_presets(self, cfg: dict):
        menu = self.menu_presets
        menu.clear()

        def add(text, lo, hi):
            act = menu.addAction(text)
            act.triggered.connect(lambda _=False, a=lo, b=hi: self.apply_range(a, b))

        if "min_mhz" in cfg:
            add(f"Celý rozsah zařízení ({cfg['min_mhz']:.0f}–{cfg['max_mhz']:.0f} MHz)",
                cfg["min_mhz"], cfg["max_mhz"])
            menu.addSeparator()
        bands = cfg.get("bands")
        if bands:
            named = [b for b in bands if "(" in b[2]]
            plain = sorted((b for b in bands if "(" not in b[2]), key=lambda b: b[0])
            for lo, hi, label in sorted(named, key=lambda b: b[0]):
                name = re.search(r"\((.*)\)", label).group(1)
                add(f"{lo:.0f}–{hi:.0f} MHz   {name}", lo, hi)
            if named and plain:
                menu.addSeparator()
            for lo, hi, _ in plain:
                add(f"{lo:.0f}–{hi:.0f} MHz", lo, hi)
        else:
            for label, lo, hi in RANGE_PRESETS:
                if lo not in (None, -1):
                    add(label, lo, hi)

    def apply_range(self, lo: float | None = None, hi: float | None = None):
        if lo is None:
            lo, hi = self.sp_from.value(), self.sp_to.value()
        if hi - lo < 1:
            QMessageBox.warning(self, "AirViewer", "Konec rozsahu musí být větší než začátek.")
            return
        src = self.source
        if not src or not src.supports_range:
            return
        self._set_range_fields(lo, hi)
        src.request_range(lo, hi)
        self.statusBar().showMessage(f"Měním rozsah na {fmt_num(lo)}–{fmt_num(hi)} MHz…")
        self.log_dialog.append(f"Požadavek na rozsah {lo:g}–{hi:g} MHz")
        # zapamatovat pro další připojení (dialog i F5)
        st = QSettings("AirViewer", "AirViewer")
        st.setValue("range_idx", CUSTOM_RANGE_IDX)
        st.setValue("range_lo", lo)
        st.setValue("range_hi", hi)
        if self.last_conn and self.last_conn[0] == "live":
            self.last_conn = ("live", dataclasses.replace(self.last_conn[1], range_mhz=(lo, hi)))

    def _channel_at(self, f_mhz: float):
        if self._ch_freqs is not None and len(self._ch_freqs):
            i = int(np.argmin(np.abs(self._ch_freqs - f_mhz)))
            return self._ch_nums[i] if abs(self._ch_freqs[i] - f_mhz) <= 2.5 else None
        return channel_of(f_mhz)

    def _on_frame(self, gen, ts, _nr, values):
        if gen != self.gen:
            return
        if self.range_mhz is None:
            self.range_mhz = (0.0, float(values.size))
        self.model.add(ts, values)
        self.frame_times.append(time.monotonic())
        self.dirty = True

    def _on_log(self, gen, text):
        if gen == self.gen:
            self.log_dialog.append(text)

    def _on_error(self, gen, text):
        if gen != self.gen:
            return
        self.statusBar().showMessage("Chyba: " + text.splitlines()[0])
        self.log_dialog.append("CHYBA: " + text)
        box = QMessageBox(QMessageBox.Icon.Critical, "AirViewer – chyba", text, parent=self)
        btn_log = box.addButton("Zobrazit log", QMessageBox.ButtonRole.ActionRole)
        btn_retry = box.addButton("Připojit…", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Zavřít", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is btn_log:
            self.show_log()
        elif box.clickedButton() is btn_retry:
            self.open_connect_dialog()

    def _on_finished(self, gen):
        if gen == self.gen:
            self.source = None
            self.range_box.setEnabled(False)
            if not self.statusBar().currentMessage().startswith(("Chyba", "Přehrávání dokončeno")):
                self.statusBar().showMessage("Odpojeno")

    # ------------------------------------------------------------ kreslení
    def _set_x_range(self, f0, f1):
        self.pw_wf.getPlotItem().getViewBox().setXRange(f0, f1, padding=0)

    def reset_zoom(self):
        if self.range_mhz:
            self._set_x_range(*self.range_mhz)

    def reset_data(self):
        self.model.reset()
        self.frame_times.clear()
        self.img_wf.clear()
        self.img_hist.clear()
        for c in self.series:
            c.setData([], [])
        self.scale_hits.set_range(0, 10)
        self.lbl_frames.setText("Snímků: 0")
        self.dirty = False

    def _render(self):
        if not self.dirty or self.range_mhz is None or self.model.n == 0:
            return
        self.dirty = False
        m = self.model
        f0, f1 = self.range_mhz
        width = f1 - f0

        data, ts = m.waterfall()
        el = (ts - m.t_start) / 60.0                     # minuty od prvního snímku
        y0 = float(el[0])
        row_h = (float(el[-1]) - y0) / (len(el) - 1) if len(el) > 1 else 1 / 60
        img_top = float(el[-1]) + max(row_h, 1e-4)
        self.img_wf.setImage(data, autoLevels=False, levels=POWER_LEVELS, lut=POWER_LUT)
        self.img_wf.setRect(QRectF(f0, y0, width, img_top - y0))
        self.pw_wf.getPlotItem().getViewBox().setYRange(y0, img_top, padding=0)

        peak = int(m.hist.max())
        step = nice_step(max(peak, 1) / 7, integer=True)
        vmax = max(10.0, float(np.ceil(peak / step) * step))
        self.img_hist.setImage(m.hist, autoLevels=False, levels=(0, vmax), lut=HITS_LUT)
        self.img_hist.setRect(QRectF(f0, PMIN, width, PMAX - PMIN))
        self.scale_hits.set_range(0, vmax)

        x = f0 + (np.arange(m.n) + 0.5) * width / m.n
        self.c_cur.setData(x, m.current)
        self.c_avg.setData(x, m.avg)
        self.c_max.setData(x, m.maxv)
        self.c_chan.setData(*self._channel_bars(x, m.avg))
        self.lbl_frames.setText(f"Snímků: {m.count}")

    def _channel_bars(self, x, avg):
        centers, cw = channel_grid(*self.range_mhz)
        lin = 10 ** (avg.astype(np.float64) / 10)
        xs, ys = [], []
        for c in centers:
            a, b = np.searchsorted(x, [c - cw / 2, c + cw / 2])
            if b <= a:
                continue
            v = 10 * np.log10(lin[a:b].mean())
            left, right = c - cw / 2 + 1, c + cw / 2 - 1
            xs += [left, left, right, right]
            ys += [PMIN, v, v, PMIN]
        return np.array(xs, float), np.array(ys, float)

    def _update_fps(self):
        ft = self.frame_times
        if len(ft) >= 2 and time.monotonic() - ft[-1] < 5:
            fps = (len(ft) - 1) / max(ft[-1] - ft[0], 1e-6)
        else:
            fps = 0.0
        self.lbl_fps.setText(f"FPS: {fmt_num(fps, 1)}")

    # ------------------------------------------------------------ myš
    def _on_mouse(self, key, pos):
        vb = self.plots[key].getPlotItem().getViewBox()
        if self.range_mhz is None or not vb.sceneBoundingRect().contains(pos):
            for line in self.vlines.values():
                line.hide()
            self.lbl_hover.setText("")
            return
        pt = vb.mapSceneToView(pos)
        fx, fy = pt.x(), pt.y()
        for line in self.vlines.values():
            line.setPos(fx)
            line.show()
        parts = [f"{fmt_num(fx, 1)} MHz"]
        ch = self._channel_at(fx)
        if ch is not None:
            parts[0] += f" (kanál {ch})"
        m = self.model
        f0, f1 = self.range_mhz
        if m.n and f0 <= fx < f1:
            i = min(int((fx - f0) / (f1 - f0) * m.n), m.n - 1)
            parts.append(f"aktuální {m.current[i]:.0f} / průměr {fmt_num(m.avg[i], 1)} / max {m.maxv[i]:.0f} dBm")
            if key == "hist" and PMIN <= fy < PMAX:
                parts.append(f"{fy:.0f} dBm: {m.hist[int(fy - PMIN), i]} zásahů")
        if key == "wf":
            parts.append(f"čas {fmt_num(max(fy, 0), 2)} min")
        elif key == "rt":
            parts.append(f"kurzor {fy:.0f} dBm")
        self.lbl_hover.setText("   |   ".join(parts))

    def _on_click(self, ev):
        if ev.double():
            self.reset_zoom()

    # ------------------------------------------------------------ ostatní
    def show_log(self):
        self.log_dialog.show()
        self.log_dialog.raise_()

    def open_log_dir(self):
        folder = default_log_dir()
        os.makedirs(folder, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def save_png(self, path: str) -> bool:
        return self.centralWidget().grab().save(path)

    def save_png_dialog(self):
        docs = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
        name = os.path.join(docs, f"airview-{_dt.datetime.now():%Y%m%d-%H%M%S}.png")
        path, _ = QFileDialog.getSaveFileName(self, "Uložit obrázek", name, "PNG (*.png)")
        if path and not self.save_png(path):
            QMessageBox.warning(self, "AirViewer", "Obrázek se nepodařilo uložit.")

    def _help(self):
        QMessageBox.information(self, "Ovládání", (
            "Kolečko myši – přiblížení frekvenční osy (všechny grafy najednou)\n"
            "Tažení myší – posun po frekvenci\n"
            "Dvojklik / Ctrl+0 – zobrazit celý rozsah\n"
            "Klik na legendu Real-time View – skrýt/zobrazit křivku\n"
            "Ctrl+R – vymazat nasbíraná data\n"
            "Ctrl+L – log komunikace se zařízením\n"
            "F5 – připojit znovu se stejným nastavením"))

    def _about(self):
        QMessageBox.about(self, "O aplikaci", (
            f"<b>AirViewer {__version__}</b><br>"
            "Náhrada Java klienta Ubiquiti airView pro zařízení airMAX (airOS 5.x / 6.x).<br><br>"
            "Protokol podle projektu <i>py-ubnt-airviewer</i> (AnyWi Technologies, BSD licence).<br>"
            "Záznamy (.dat) jsou kompatibilní s py-ubnt-airviewer."))

    def closeEvent(self, ev):
        self.stop_source()
        st = QSettings("AirViewer", "AirViewer")
        st.setValue("geometry", self.saveGeometry())
        st.setValue("splitter", self.splitter.saveState())
        super().closeEvent(ev)


# --------------------------------------------------------------------------- #
def parse_args(argv):
    ap = argparse.ArgumentParser(prog="AirViewer", description="Spektrální analyzátor UBNT airView")
    ap.add_argument("--demo", action="store_true", help="spustit se simulovanými daty")
    ap.add_argument("--replay", metavar="SOUBOR", help="přehrát záznam")
    ap.add_argument("--speed", type=float, default=10.0, help="rychlost přehrávání (0 = max)")
    ap.add_argument("--host", help="připojit se rovnou k zařízení")
    ap.add_argument("--user", default="ubnt")
    ap.add_argument("--password", default="ubnt")
    ap.add_argument("--scheme", default="auto", choices=["auto", "https", "http"])
    ap.add_argument("--web-port", type=int, default=0)
    ap.add_argument("--airview-port", type=int, default=18888)
    ap.add_argument("--range", metavar="OD-DO", help="rozsah v MHz, např. 5150-5875")
    ap.add_argument("--record", metavar="SLOŽKA", default="", help="nahrávat data do složky")
    ap.add_argument("--no-debug-log", action="store_true", help="neukládat ladicí log")
    ap.add_argument("--screenshot", metavar="PNG", help=argparse.SUPPRESS)
    ap.add_argument("--quit-after", type=float, default=0, help=argparse.SUPPRESS)
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    app = QApplication(sys.argv[:1])
    app.setApplicationName("AirViewer")
    app.setWindowIcon(make_icon())
    win = MainWindow()
    win.show()

    if args.demo:
        win.start("demo", None)
    elif args.replay:
        win.start("replay", (args.replay, args.speed))
    elif args.host:
        rng = None
        if args.range:
            lo, hi = (float(x) for x in args.range.split("-"))
            rng = (lo, hi)
        win.start("live", LiveConfig(host=args.host, username=args.user, password=args.password,
                                     scheme=args.scheme, web_port=args.web_port,
                                     airview_port=args.airview_port, range_mhz=rng,
                                     record_path=args.record,
                                     debug_path="" if args.no_debug_log else default_log_dir()))
    elif not win.open_connect_dialog():
        return 0

    if args.quit_after:
        def finish():
            if args.screenshot:
                win.save_png(args.screenshot)
            win.close()
            app.quit()
        QTimer.singleShot(int(args.quit_after * 1000), finish)
    return app.exec()
