"""AirViewer – GUI (PySide6 + pyqtgraph)."""
from __future__ import annotations

import argparse
import dataclasses
import datetime as _dt
import functools
import html
import os
import re
import sys
import threading
import time
import traceback
from collections import deque

os.environ.setdefault("PYQTGRAPH_QT_LIB", "PySide6")

import numpy as np  # noqa: E402
import pyqtgraph as pg  # noqa: E402
from PySide6.QtCore import (  # noqa: E402
    QEvent, QObject, QPointF, QRectF, QSettings, QSize, QStandardPaths, Qt, QTimer, QUrl, Signal,
)
from PySide6.QtGui import (  # noqa: E402
    QAction, QActionGroup, QColor, QDesktopServices, QFont, QIcon, QImage, QKeySequence, QPainter, QPainterPath, QPen, QPixmap,
)
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout,
    QFrame, QAbstractItemView, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
    QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QSplitter,
    QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from . import __version__, finder, i18n  # noqa: E402
from .i18n import fmt_num, tr, trn  # noqa: E402
from .protocol import (  # noqa: E402
    NODATA, RANGE_PRESETS, DemoSource, LiveConfig, LiveSource, Recorder, ReplaySource, Sink, format_frame,
    format_range,
)

CUSTOM_RANGE_IDX = next(i for i, p in enumerate(RANGE_PRESETS) if p[1] == -1)

pg.setConfigOptions(imageAxisOrder="row-major", antialias=False)

PMIN, PMAX = -130.0, -10.0           # rozsah osy dBm (waveform / real-time)
BUSY_DB = finder.BUSY_DB             # vzorek o tolik nad šumem = kanál „vytížený“ (i v hledání frekvence)
BAR_LABEL_MIN = 45                   # nejmenší šířka popisku zařízení a nejklidnějšího kanálu (px)
REC_SAMPLE = "● {d}{d}{d}:{d}{d}:{d}{d}"  # nejkratší podoba ukazatele nahrávání (do 999 h), d = číslice
CHANNEL_HALF_MHZ = 10.0              # statistika kanálu z okna ±10 MHz (20MHz spoj)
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
COL_CHANNELS = QColor(40, 115, 130)
COL_FIND_P90 = QColor(255, 160, 40)
COL_FIND_MED = QColor(60, 200, 170)
COL_FIND_NOISE = QColor(140, 140, 140)
COL_FIND_FILL = QColor(255, 160, 40, 50)
COL_HIGHLIGHT = QColor(255, 255, 255, 38)
OCC_MAX = 0.4                        # vytížení, při kterém je políčko kanálu úplně červené
OCC_LUT = _lut([
    (0.00, (40, 115, 130)), (0.12, (70, 140, 110)), (0.30, (190, 175, 35)), (0.60, (225, 115, 30)),
    (1.00, (200, 35, 35)),
])
EXCESS_MAX_DB = 20.0                 # rušení tolik dB nad šumem = políčko kanálu úplně červené


def occ_color(occ: float | None) -> QColor:
    if occ is None:
        return QColor(70, 78, 82)
    r, g, b = OCC_LUT[min(255, int(occ / OCC_MAX * 255))]
    return QColor(int(r), int(g), int(b))


def excess_color(db: float) -> QColor:
    """Barva podle toho, o kolik dB je rušení nad šumem – stejná škála jako vytížení kanálů."""
    r, g, b = OCC_LUT[int(np.clip(db / EXCESS_MAX_DB, 0.0, 1.0) * 255)]
    return QColor(int(r), int(g), int(b))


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


def fmt_duration(seconds: float) -> str:
    if seconds < 90:
        return tr("{n} s", n=f"{seconds:.0f}")
    if seconds < 5400:
        return tr("{n} min", n=fmt_num(seconds / 60, 1))
    return tr("{n} h", n=fmt_num(seconds / 3600, 1))


def range_to_mhz(lo: float, hi: float) -> tuple[float, float]:
    """Rozsah v Hz (zařízení), kHz nebo MHz (starší nahrávky) převede na MHz.

    0 – n·10⁶ je osa čísel binů z přehrávání nahrávky bez rozsahu (n hodnot), i když je n < 100."""
    if lo == 0 and hi >= 1e6 and hi % 1e6 == 0:
        return 0.0, hi / 1e6
    div = 1e6 if hi >= 1e8 else (1e3 if hi >= 1e5 else 1.0)
    return lo / div, hi / div


def channel_of(f_mhz: float) -> int | None:
    if 5000 < f_mhz <= 6100:                 # pod 5000 MHz by vycházela záporná čísla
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


@dataclasses.dataclass
class ChannelInfo:
    """Kanál v pásu pod Real-time View a jeho statistika (okno ±10 MHz kolem středu)."""
    num: int
    center: float                      # MHz
    box: float                         # šířka políčka v pásu, MHz
    occ: float | None = None           # podíl vzorků nad šumem (0–1)
    avg: float | None = None           # průměrná úroveň, dBm
    mx: float | None = None            # maximum, dBm


def channel_plan(f0: float, f1: float) -> list[ChannelInfo]:
    """Kanály, jejichž políčko zasahuje do rozsahu f0–f1 MHz.

    2,4 GHz: kanály 1–13 po 5 MHz a 14 na 2484 MHz. 5 GHz: 20MHz kanály 36–64, 100–144, 149–177."""
    plan = [ChannelInfo(n, 2407.0 + 5 * n, 5.0) for n in range(1, 14)] + [ChannelInfo(14, 2484.0, 5.0)]
    for a, b in ((36, 64), (100, 144), (149, 177)):
        plan += [ChannelInfo(n, 5000.0 + 5 * n, 20.0) for n in range(a, b + 1, 4)]
    return [c for c in plan if f0 < c.center + c.box / 2 and c.center - c.box / 2 < f1]


def device_channel_plan(freqs, nums, f0: float, f1: float) -> list[ChannelInfo]:
    """Pás kanálů ze seznamu kanálů zařízení (CONFIGURATION) – pro pásma bez plánu Wi-Fi
    (M900, M3/M365, 4,9 GHz). V úzkém rozsahu všechny kanály, v širokém (≥ 100 MHz) jen
    nepřekrývající se 20MHz kanály, jako u 5 GHz."""
    if freqs is None or nums is None:
        return []
    chans = sorted((float(f), n) for f, n in zip(freqs, nums) if f0 <= f <= f1)
    if not chans:
        return []
    gaps = [b[0] - a[0] for a, b in zip(chans, chans[1:]) if b[0] - a[0] > 0.5]
    spacing = max(5.0, min(gaps)) if gaps else 20.0
    box = 20.0 if f1 - f0 >= 100 else min(spacing, 20.0)
    plan: list[ChannelInfo] = []
    for f, n in chans:
        if not plan or f - plan[-1].center >= box - 1e-6:
            plan.append(ChannelInfo(n, f, box))
    return plan


def channel_stats(plan: list[ChannelInfo], x: np.ndarray, model: "SpectrumModel",
                  half: float = CHANNEL_HALF_MHZ) -> ChannelInfo | None:
    """Doplní statistiku kanálů z nasbíraných dat; vrátí nejklidnější kanál.

    Počítá se z okna ±`half` MHz (šířka 20MHz spoje), kanál s méně než polovinou okna
    v naskenovaném rozsahu zůstane bez statistiky. Nejklidnější = nejmenší vytížení,
    při shodě nižší průměrná úroveň; přednost má kanál v bezlicenčním pásmu (ne 14, ne nad
    5875 MHz) a pak kanál, jehož okno je naskenované celé (u okraje rozsahu může být rušení
    právě v nenaskenované části) – když v rozsahu žádný takový není, pak kterýkoli."""
    step = float(x[1] - x[0]) if len(x) > 1 else 1.0
    best = best_key = None
    for c in plan:
        c.occ = c.avg = c.mx = None
        a, b = np.searchsorted(x, [c.center - half, c.center + half])
        if (b - a) * step < half:
            continue
        cnt = model.samples[a:b]
        total = int(cnt.sum())
        if total == 0:
            continue
        seen = cnt > 0
        c.occ = float(model.busy[a:b].sum()) / total
        c.avg = float(10 * np.log10(np.mean(10 ** (model.avg[a:b][seen].astype(np.float64) / 10))))
        c.mx = float(model.maxv[a:b][seen].max())
        whole = x[0] - step <= c.center - half and c.center + half <= x[-1] + step
        tier = (0 if finder.licence_free(c.center - half, c.center + half) else 2) + (0 if whole else 1)
        key = (tier, round(c.occ * 100), c.avg)
        if best_key is None or key < best_key:
            best, best_key = c, key
    return best


# --------------------------------------------------------------------------- #
#  Data
# --------------------------------------------------------------------------- #
NOISE_SPREAD_DB = 12.0               # čistý šum: medián je asi 9 dB (95 % snímků do 12 dB) nad 10. percentilem


def frame_floor(vals: np.ndarray) -> float:
    """Odhad šumového dna ze snímku (jen platné hodnoty).

    Medián – dokud signály nezaberou víc než polovinu binů. Při úzkém rozsahu kolem stále
    vysílajících spojů by medián byl úroveň signálu (vytížení pak všude 0 %), proto nejvýš
    10. percentil + typický rozptyl šumu; u běžného snímku vychází medián jako dřív."""
    p10, med = np.percentile(vals, (10, 50))
    return float(min(med, p10 + NOISE_SPREAD_DB))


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
        self.floor = None             # odhad šumového dna, dBm

    def _alloc(self, n: int) -> None:
        self.n = n
        self.count = 0
        self.t_start = None
        self._sum = np.zeros(n, np.float64)
        self._cnt = np.zeros(n, np.int64)
        self.busy = np.zeros(n, np.int64)
        self.floor = None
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
        if valid.any():
            # šum = medián snímku; dolů hned, nahoru pomalu (plné pásmo signálů ho nezvedne)
            med = frame_floor(vals[valid])
            self.floor = med if self.floor is None or med < self.floor else self.floor + 0.02 * (med - self.floor)
            self.busy += valid & (vals > self.floor + BUSY_DB)
        self.rows[self.head] = vals
        self.row_ts[self.head] = ts
        self.head = (self.head + 1) % self.max_rows
        self.filled = min(self.filled + 1, self.max_rows)
        idx = np.clip((vals - PMIN).astype(np.int32), 0, self.hist.shape[0] - 1)
        self.hist[idx[valid], self._cols[valid]] += 1

    @property
    def samples(self) -> np.ndarray:
        """Počet platných vzorků v každém binu."""
        return self._cnt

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
    """Události zdroje (pracovní vlákno) → signály Bridge okna; každá nese číslo generace.

    Při změně jazyka se běžící zdroj předá novému oknu: `hold()` události podrží, staré okno
    zpracuje, co už má ve frontě, a `retarget()` podržené pošle novému oknu – nic se neztratí
    ani nepřehází."""

    def __init__(self, bridge: Bridge, gen: int):
        self._lock = threading.Lock()
        self._target = (bridge, gen)
        self._held: list | None = None

    def hold(self) -> None:
        with self._lock:
            if self._held is None:
                self._held = []

    def retarget(self, bridge: Bridge | None, gen: int) -> None:
        """Další události půjdou jinému oknu; podržené se mu doručí hned (volá vlákno GUI).
        `bridge` None = zdroj byl zastaven, jeho další události se zahodí."""
        with self._lock:
            self._target = (bridge, gen)
            held, self._held = self._held, None
        if bridge is None:
            return
        for name, args in held or ():
            getattr(bridge, name).emit(gen, *args)

    def _emit(self, name: str, *args) -> None:
        with self._lock:
            if self._held is not None:
                self._held.append((name, args))
                return
            bridge, gen = self._target
            if bridge is None:
                return
            try:
                getattr(bridge, name).emit(gen, *args)    # do jiného vlákna jen zařadí do fronty
            except RuntimeError:                          # okno (a jeho Bridge) už zaniklo
                pass

    def status(self, text): self._emit("status", text)
    def device(self, text): self._emit("device", text)
    def config(self, cfg): self._emit("devconfig", dict(cfg))
    def range(self, lo, hi): self._emit("scan_range", float(lo), float(hi))
    def frame(self, ts, nr, values): self._emit("frame", float(ts), nr, values)
    def log(self, text): self._emit("log", text)
    def error(self, text): self._emit("error", text)
    def finished(self): self._emit("finished")


# --------------------------------------------------------------------------- #
#  Grafické prvky
# --------------------------------------------------------------------------- #
class NiceAxis(pg.AxisItem):
    """Osa s „hezkými“ kroky (1-2-2,5-5) a formátem čísel podle jazyka."""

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
        self.setToolTip(tr("Click to hide / show the trace"))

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

    def set_visible(self, i: int, on: bool) -> None:
        if self.visible[i] != on:
            self.visible[i] = on
            self.update()
            self.toggled.emit(i, on)

    def mousePressEvent(self, ev):
        for i, rect in enumerate(self._rects):
            if rect.contains(ev.position()):
                self.set_visible(i, not self.visible[i])
                return


class ChannelStrip(pg.GraphicsObject):
    """Pás s čísly kanálů u spodního okraje Real-time View.

    Políčka mají pevnou výšku v pixelech a barvu podle vytížení kanálu (zelená = klid,
    červená = obsazeno, šedá = málo dat); nejklidnější kanál má bílý rámeček."""
    HEIGHT = 17

    def __init__(self):
        super().__init__()
        self.entries: list[ChannelInfo] = []
        self.best: ChannelInfo | None = None
        self.setZValue(5)
        self._font = QFont()
        self._font.setPointSizeF(7.5)
        self._bold = QFont(self._font)
        self._bold.setBold(True)

    def set_data(self, entries: list[ChannelInfo], best: ChannelInfo | None) -> None:
        self.entries, self.best = entries, best
        self.update()

    def _fill(self, entry) -> QColor:
        return occ_color(entry.occ)

    def _label(self, entry) -> str:
        return str(entry.num)

    def entry_at(self, f_mhz: float) -> ChannelInfo | None:
        for c in self.entries:
            if abs(f_mhz - c.center) <= c.box / 2:
                return c
        return None

    def view_changed(self, *_):
        self.prepareGeometryChange()
        self.update()

    def boundingRect(self):
        vb = self.getViewBox()
        return QRectF(vb.viewRect()) if vb is not None else QRectF()

    def paint(self, p, *_):
        vb = self.getViewBox()
        if vb is None or not self.entries:
            return
        vr = vb.viewRect()
        t = p.transform()
        a, b = t.map(QPointF(vr.left(), vr.top())), t.map(QPointF(vr.right(), vr.bottom()))
        left, right, bottom = min(a.x(), b.x()), max(a.x(), b.x()), max(a.y(), b.y())
        top = bottom - self.HEIGHT

        def px(f):
            return t.map(QPointF(f, vr.top())).x()

        p.save()
        p.resetTransform()
        p.setClipRect(QRectF(left, top, right - left, self.HEIGHT))
        p.fillRect(QRectF(left, top, right - left, self.HEIGHT), QColor(18, 18, 18))
        boxes = []
        for c in self.entries:
            x0, x1 = px(c.center - c.box / 2), px(c.center + c.box / 2)
            if x1 < left or x0 > right:
                continue
            rect = QRectF(x0 + 0.5, top + 1, max(1.0, x1 - x0 - 1), self.HEIGHT - 2)
            p.fillRect(rect, self._fill(c))
            if c is self.best:
                p.setPen(QPen(QColor(255, 255, 255), 2))
                p.drawRect(rect.adjusted(1, 1, -1, -1))
            boxes.append((c, rect))
        # čísla: nejdřív nejklidnější kanál, pak zleva ta, která se nepřekrývají
        placed: list[tuple[float, float]] = []
        order = sorted(boxes, key=lambda br: br[0] is not self.best)
        for c, rect in order:
            text = self._label(c)
            if not text:
                continue
            p.setFont(self._bold if c is self.best else self._font)
            fm = p.fontMetrics()
            w = fm.horizontalAdvance(text)
            cx = rect.center().x()
            span = (cx - w / 2 - 3, cx + w / 2 + 3)
            if any(span[0] < r and l < span[1] for l, r in placed):
                continue
            placed.append(span)
            y = rect.center().y() + (fm.ascent() - fm.descent()) / 2
            p.setPen(QColor(0, 0, 0, 200))
            p.drawText(QPointF(cx - w / 2 + 1, y + 1), text)
            p.setPen(QColor(255, 255, 255))
            p.drawText(QPointF(cx - w / 2, y), text)
        p.restore()


class ElidedLabel(QLabel):
    """Popisek, který se při nedostatku místa zkrátí „…“; celý text je pak v tooltipu."""

    def __init__(self, text: str = "", tip: str = "", min_width: int = 60):
        super().__init__(text)
        self._min_width = min_width
        self._shorts: tuple[str, ...] = ()  # kratší podoby textu (od nejdelší), když se celý nevejde
        self.set_tip(tip)

    def set_min_width(self, width: int) -> None:
        if width != self._min_width:
            self._min_width = width
            self.updateGeometry()

    def set_short(self, *texts: str) -> None:
        if texts != self._shorts:
            self._shorts = texts
            self.update()

    def set_tip(self, tip: str) -> None:
        self._tip = tip
        self.setToolTip(tip)
        self.update()

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), getattr(self, "_min_width", 60)), hint.height())

    def paintEvent(self, _ev):
        p = QPainter(self)
        rect = self.contentsRect()
        fm = self.fontMetrics()
        text = self.text()
        if fm.horizontalAdvance(text) > rect.width():
            # první kratší podoba, která se vejde; když žádná, zkrátí se „…“ ta nejkratší
            text = next((s for s in self._shorts if fm.horizontalAdvance(s) <= rect.width()),
                        fm.elidedText(self._shorts[-1] if self._shorts else text,
                                      Qt.TextElideMode.ElideRight, rect.width()))
        self.style().drawItemText(p, rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                                  self.palette(), self.isEnabled(), text, self.foregroundRole())
        tip = self._tip if text == self.text() else "\n\n".join(t for t in (self.text(), self._tip) if t)
        if self.toolTip() != tip:
            self.setToolTip(tip)


class CounterLabel(QLabel):
    """Počítadlo v horní liště – šířka podle vzorového (nejdelšího obvyklého) textu, aby rostoucí
    číslo nezvětšovalo minimální šířku okna (okno u minimální šířky by se samo rozšiřovalo)."""

    def __init__(self, text: str, sample: str):
        super().__init__(text)
        self._sample = sample

    def _wide(self, size: QSize) -> QSize:
        m = self.contentsMargins()
        fm = self.fontMetrics()
        w = (max(fm.horizontalAdvance(self._sample), fm.boundingRect(self._sample).width()) + 1
             + m.left() + m.right() + 2 * self.margin())
        return QSize(max(size.width(), w), size.height())

    def sizeHint(self):
        return self._wide(super().sizeHint())

    def minimumSizeHint(self):
        return self._wide(super().minimumSizeHint())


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
        lbl = self.title = QLabel(title)
        lbl.setObjectName("panelTitle")
        hl.addWidget(lbl)
        hl.addStretch(1)
        hl.addWidget(right)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(header)
        lay.addWidget(plot, 1)


def fit_default_size(win: QWidget, w: int, h: int, center: bool = False) -> None:
    """Výchozí velikost okna – nejvýš taková, aby se i s rámečkem a titulkem vešlo na obrazovku
    (notebook 1920×1080 při 150 % má jen ~1280×680 bodů). `center`: umístit doprostřed."""
    scr = win.screen() or QApplication.primaryScreen()
    if scr is None:
        win.resize(w, h)
        return
    av = scr.availableGeometry()
    fw, fh = 16, 48                    # rámeček a titulek (před prvním zobrazením ještě neznámé)
    w, h = max(200, min(w, av.width() - fw)), max(200, min(h, av.height() - fh))
    win.resize(w, h)
    if center:
        w, h = win.width(), win.height()           # nejmenší velikost okna může být větší
        win.move(av.x() + max(0, (av.width() - w - fw) // 2), av.y() + max(0, (av.height() - h - fh) // 2))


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


REPLAY_SPEEDS = [("1× (real time)", 1.0), ("2×", 2.0), ("5×", 5.0), ("10×", 10.0),
                 ("50×", 50.0), ("As fast as possible", 0.0)]


def ask_replay(parent) -> tuple[str, float] | None:
    settings = QSettings("AirViewer", "AirViewer")
    start = settings.value("replay_dir", default_record_dir())
    path, _ = QFileDialog.getOpenFileName(parent, tr("Play recording"), start,
                                          tr("airView recordings (*.dat *.txt *.log);;All files (*)"))
    if not path:
        return None
    settings.setValue("replay_dir", os.path.dirname(path))
    labels = [tr(s[0]) for s in REPLAY_SPEEDS]
    label, ok = QInputDialog.getItem(parent, tr("Playback speed"), tr("Speed:"), labels, 3, False)
    if not ok:
        return None
    return path, REPLAY_SPEEDS[labels.index(label)][1]


PROJECT_URL = "https://github.com/HelFixCZ/AirViewer"


def show_about(parent) -> None:
    QMessageBox.about(parent, tr("About"), tr(
        "<b>AirViewer {version}</b><br>"
        "Replacement for the Ubiquiti airView Java client for airMAX devices (airOS 5.x / 6.x).<br><br>"
        "Protocol based on the <i>py-ubnt-airviewer</i> project (AnyWi Technologies, BSD license).<br>"
        "Recordings (.dat) are compatible with py-ubnt-airviewer.", version=__version__)
        + f'<br><br><a href="{PROJECT_URL}">{PROJECT_URL}</a>')


class ConnectDialog(QDialog):
    def __init__(self, parent=None, state: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Connect to device – AirViewer"))
        self.setWindowIcon(make_icon())
        self.s = QSettings("AirViewer", "AirViewer")
        self.kind: str | None = None
        self.arg = None
        s = self.s
        remember = s.value("remember", False, type=bool)

        title = QLabel(tr("Connect to a Ubiquiti airMAX device"))
        f = title.font()
        f.setPointSizeF(f.pointSizeF() + 3)
        f.setBold(True)
        title.setFont(f)
        self.cmb_lang = QComboBox()
        for code, name in i18n.LANGUAGES.items():
            self.cmb_lang.addItem(name, code)
        self.cmb_lang.setCurrentIndex(list(i18n.LANGUAGES).index(i18n.language()))
        self.cmb_lang.currentIndexChanged.connect(self._language_changed)
        head = QHBoxLayout()
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(QLabel(tr("Language:")))
        head.addWidget(self.cmb_lang)

        self.ed_host = QLineEdit(s.value("host", "192.168.1.20"))
        self.ed_host.setPlaceholderText(tr("e.g. 192.168.1.20"))
        self.ed_user = QLineEdit(s.value("user", "ubnt"))
        self.ed_pass = QLineEdit(s.value("password", "") if remember else "")
        self.ed_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self.cb_remember = QCheckBox(tr("Remember password"))
        self.cb_remember.setToolTip(tr("The password is stored unencrypted in the Windows registry "
                                       "(HKCU\\Software\\AirViewer)."))
        self.cb_remember.setChecked(remember)

        self._updating = False
        self.cmb_range = QComboBox()
        for label, _, _ in RANGE_PRESETS:
            self.cmb_range.addItem(tr(label))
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
        cr.addWidget(QLabel(tr("From")))
        cr.addWidget(self.sp_lo)
        cr.addWidget(QLabel(tr("To")))
        cr.addWidget(self.sp_hi)
        cr.addStretch(1)
        self.cmb_range.currentIndexChanged.connect(self._preset_changed)
        self.cmb_range.setCurrentIndex(min(s.value("range_idx", 0, type=int), len(RANGE_PRESETS) - 1))
        self._preset_changed(self.cmb_range.currentIndex())

        form = QFormLayout()
        form.addRow(tr("Device address:"), self.ed_host)
        form.addRow(tr("User:"), self.ed_user)
        form.addRow(tr("Password:"), self.ed_pass)
        form.addRow("", self.cb_remember)
        form.addRow(tr("Frequency range:"), self.cmb_range)
        form.addRow("", self.custom_row)
        hint = QLabel(tr("The narrower the range, the faster the charts update. "
                          "The range can also be changed while running."))
        hint.setStyleSheet("color:#707070;")
        hint.setWordWrap(True)
        form.addRow("", hint)

        # --- rozšířené ---
        self.btn_adv = QToolButton()
        self.btn_adv.setText(tr("Advanced settings"))
        self.btn_adv.setCheckable(True)
        self.btn_adv.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_adv.setAutoRaise(True)
        self.btn_adv.toggled.connect(self._toggle_adv)
        self.adv = QWidget()
        af = QFormLayout(self.adv)
        af.setContentsMargins(16, 0, 0, 0)
        self.cmb_scheme = QComboBox()
        self.cmb_scheme.addItems([tr("Automatic (HTTPS, then HTTP)"), "HTTPS", "HTTP"])
        self.cmb_scheme.setCurrentIndex(s.value("scheme_idx", 0, type=int))
        self.sp_webport = QSpinBox()
        self.sp_webport.setRange(0, 65535)
        self.sp_webport.setSpecialValueText(tr("default"))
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
        self.sp_timeout.setToolTip(tr("After switching to airView, the device is often unreachable for a while. "
                                      "The device itself waits for a client for about 90 s, "
                                      "then returns to normal mode."))
        self.cb_skip = QCheckBox(tr("airView is already running on the device – don't log in via web"))
        self.cb_skip.setChecked(s.value("skip_login", False, type=bool))
        self.cb_record = QCheckBox(tr("Record data to folder:"))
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
        af.addRow(tr("Web interface:"), web_row)
        af.addRow(tr("airView port:"), self.sp_avport)
        af.addRow(tr("Wait for airView to start:"), self.sp_timeout)
        af.addRow("", self.cb_skip)
        af.addRow(self.cb_record, rec_row)
        self.cb_debug = QCheckBox(tr("Save debug log – everything the device sends (Documents\\AirViewer\\logs)"))
        self.cb_debug.setChecked(s.value("debug_log", True, type=bool))
        self.cb_debug.setToolTip(tr("One file per connection. Useful for analysis when something doesn't work."))
        af.addRow("", self.cb_debug)

        note = QLabel(tr("While scanning, the device interrupts wireless traffic (clients are disconnected). "
                         "After AirViewer disconnects, the device usually returns to normal operation "
                         "within ~10 s."))
        note.setWordWrap(True)
        note.setStyleSheet("color:#7a5a00; background:#fff6d5; border:1px solid #e8d48a; padding:6px;")

        btn_demo = QPushButton("Demo")
        btn_demo.setToolTip(tr("Simulated data without a device"))
        btn_demo.clicked.connect(self._demo)
        btn_replay = QPushButton(tr("Play recording…"))
        btn_replay.clicked.connect(self._replay)
        btn_about = QPushButton(tr("About…"))
        btn_about.setAutoDefault(False)
        btn_about.clicked.connect(lambda: show_about(self))
        btn_cancel = QPushButton(tr("Cancel"))
        btn_cancel.clicked.connect(self.reject)
        self.btn_connect = QPushButton(tr("Connect"))
        self.btn_connect.setDefault(True)
        self.btn_connect.clicked.connect(self._connect)
        buttons = QHBoxLayout()
        buttons.addWidget(btn_demo)
        buttons.addWidget(btn_replay)
        buttons.addStretch(1)
        buttons.addWidget(btn_about)
        buttons.addWidget(btn_cancel)
        buttons.addWidget(self.btn_connect)

        lay = QVBoxLayout(self)
        lay.addLayout(head)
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
        if state:
            self._restore(state)
        self.setMinimumWidth(500)
        (self.ed_pass if self.ed_host.text() and not self.ed_pass.text() else self.ed_host).setFocus()

    def state(self) -> dict:
        """Rozpracované údaje – přenesou se do dialogu v jiném jazyce."""
        return {
            "host": self.ed_host.text(), "user": self.ed_user.text(), "password": self.ed_pass.text(),
            "remember": self.cb_remember.isChecked(), "range_idx": self.cmb_range.currentIndex(),
            "range_lo": self.sp_lo.value(), "range_hi": self.sp_hi.value(),
            "scheme_idx": self.cmb_scheme.currentIndex(), "web_port": self.sp_webport.value(),
            "av_port": self.sp_avport.value(), "start_timeout": self.sp_timeout.value(),
            "skip_login": self.cb_skip.isChecked(), "record": self.cb_record.isChecked(),
            "record_dir": self.ed_recdir.text(), "debug_log": self.cb_debug.isChecked(),
            "adv_open": self.btn_adv.isChecked(),
        }

    def _restore(self, st: dict) -> None:
        self.ed_host.setText(st["host"])
        self.ed_user.setText(st["user"])
        self.ed_pass.setText(st["password"])
        self.cb_remember.setChecked(st["remember"])
        self.cmb_range.setCurrentIndex(st["range_idx"])
        self._updating = True
        self.sp_lo.setValue(st["range_lo"])
        self.sp_hi.setValue(st["range_hi"])
        self._updating = False
        self.cmb_scheme.setCurrentIndex(st["scheme_idx"])
        self.sp_webport.setValue(st["web_port"])
        self.sp_avport.setValue(st["av_port"])
        self.sp_timeout.setValue(st["start_timeout"])
        self.cb_skip.setChecked(st["skip_login"])
        self.cb_record.setChecked(st["record"])
        self.ed_recdir.setText(st["record_dir"])
        self.cb_debug.setChecked(st["debug_log"])
        self.btn_adv.setChecked(st["adv_open"])

    def _language_changed(self, idx: int):
        self.kind, self.arg = "language", self.cmb_lang.itemData(idx)
        self.accept()

    def _preset_changed(self, idx: int):
        _, lo, hi = RANGE_PRESETS[idx]
        whole = lo is None
        self.sp_lo.setEnabled(not whole)
        self.sp_hi.setEnabled(not whole)
        self.custom_row.setToolTip(tr("The range is read from the device (min. – max.)") if whole else "")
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
        d = QFileDialog.getExistingDirectory(self, tr("Recordings folder"), self.ed_recdir.text())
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
            QMessageBox.warning(self, "AirViewer", tr("Enter the IP address or name of the device."))
            self.ed_host.setFocus()
            return
        _, lo, hi = RANGE_PRESETS[self.cmb_range.currentIndex()]
        if lo is not None:
            lo, hi = self.sp_lo.value(), self.sp_hi.value()
            if hi - lo < 1:
                QMessageBox.warning(self, "AirViewer", tr("The end of the range must be greater than the start."))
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
        self.setWindowTitle(tr("Communication log – AirViewer"))
        self.resize(820, 420)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setMaximumBlockCount(5000)
        self.text.setFont(QFont("Consolas", 9))
        btn_copy = QPushButton(tr("Copy all"))
        btn_copy.clicked.connect(lambda: QApplication.clipboard().setText(self.text.toPlainText()))
        btn_clear = QPushButton(tr("Clear"))
        btn_clear.clicked.connect(self._clear)
        btn_close = QPushButton(tr("Close"))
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

    def _clear(self) -> None:
        self.text.clear()
        if _RELAY is not None:                     # vnitřní chyby se po vymazání logu zapíšou znovu
            _RELAY._seen.clear()


@dataclasses.dataclass
class StripBox:
    """Políčko v pásu kanálů pod grafem hledání frekvence."""
    num: int                           # pořadí v seznamu (popisek)
    center: float                      # MHz
    box: float                         # šířka kanálu, MHz
    color: QColor


class OptionStrip(ChannelStrip):
    """Pás nepřekrývajících se kanálů pod grafem hledání frekvence.

    Políčko = kanál v celé šířce, barva = o kolik je rušení 90 % času nad šumem (stejná škála
    jako vytížení v Real-time View). Pořadí v seznamu je napsané jen u nejlepších a u vybraného
    kanálu (ten má bílý rámeček) – čísla u všech by se pletla s čísly kanálů."""
    LABELED = 10

    def _fill(self, entry) -> QColor:
        return entry.color

    def _label(self, entry) -> str:
        return str(entry.num) if entry.num <= self.LABELED or entry is self.best else ""


class SegmentedButtons(QWidget):
    """Několik přepínacích tlačítek vedle sebe, vybrané je tmavé (šířka kanálu, počet proudů)."""
    changed = Signal(object)

    def __init__(self, items, value):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._values = [v for _, v, _ in items]
        self.group = QButtonGroup(self)
        for i, (text, _, tip) in enumerate(items):
            btn = QToolButton()
            btn.setObjectName("seg")
            btn.setProperty("pos", "first" if i == 0 else "next")
            btn.setText(text)
            btn.setToolTip(tip)
            btn.setCheckable(True)
            self.group.addButton(btn, i)
            lay.addWidget(btn)
        self.set_value(value)
        self.group.idClicked.connect(lambda i: self.changed.emit(self._values[i]))

    def value(self):
        return self._values[max(0, self.group.checkedId())]

    def set_value(self, value) -> None:
        self.group.button(self._values.index(value) if value in self._values else 0).setChecked(True)


def _vline() -> QFrame:
    sep = QFrame()
    sep.setFrameShape(QFrame.Shape.VLine)
    sep.setStyleSheet("color:#b0b0b0;")
    return sep


FINDER_STYLE = """
#bottombar { background:#ececec; border-top:1px solid #c8c8c8; }
#bottombar QLabel { color:#404040; }
QToolButton#seg { background:#f8f8f8; color:#202020; border:1px solid #adadad; padding:2px 9px; }
QToolButton#seg[pos="next"] { border-left:none; }
QToolButton#seg:hover { background:#ffffff; }
QToolButton#seg:checked { background:#353535; color:#ffffff; border-color:#353535; }
QTableWidget#finderTable { background:#1e1e1e; color:#e6e6e6; border:none; outline:0; }
QTableWidget#finderTable::item { padding:0 6px; border:none; }
QTableWidget#finderTable::item:selected { background:#474747; color:#ffffff; }
QTableWidget#finderTable QHeaderView { background:#2b2b2b; border:none; }
QTableWidget#finderTable QHeaderView::section { background:#2b2b2b; color:#bdbdbd; border:none;
    border-bottom:1px solid #454545; padding:3px 8px; }
QTableWidget#finderTable QScrollBar { background:#1e1e1e; border:none; margin:0; }
QTableWidget#finderTable QScrollBar:vertical { width:10px; }
QTableWidget#finderTable QScrollBar:horizontal { height:10px; }
QTableWidget#finderTable QScrollBar::handle { background:#4a4a4a; }
QTableWidget#finderTable QScrollBar::handle:hover { background:#5c5c5c; }
QTableWidget#finderTable QScrollBar::handle:vertical { min-height:24px; }
QTableWidget#finderTable QScrollBar::handle:horizontal { min-width:24px; }
QTableWidget#finderTable QScrollBar::add-line, QTableWidget#finderTable QScrollBar::sub-line {
    width:0; height:0; border:none; }
QTableWidget#finderTable QScrollBar::add-page, QTableWidget#finderTable QScrollBar::sub-page { background:none; }
QScrollArea#detailsScroll, #details { background:transparent; }
QScrollArea#detailsScroll QScrollBar:vertical { background:#1e1e1e; border:none; width:10px; margin:0; }
QScrollArea#detailsScroll QScrollBar::handle:vertical { background:#4a4a4a; min-height:24px; }
QScrollArea#detailsScroll QScrollBar::add-line, QScrollArea#detailsScroll QScrollBar::sub-line {
    width:0; height:0; border:none; }
QScrollArea#detailsScroll QScrollBar::add-page, QScrollArea#detailsScroll QScrollBar::sub-page { background:none; }
#details QLabel { color:#e6e6e6; }
#details QLabel[role="key"] { color:#999999; }
#details QLabel[role="note"] { color:#8a8a8a; }
"""


class _DetailsScroll(QScrollArea):
    """Posouvá se jen svisle – na šířku je vždy celý obsah (rozdělovač ho nesmí oříznout)."""

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        w = self.widget()
        if w is not None:
            hint.setWidth(w.minimumSizeHint().width() + self.verticalScrollBar().sizeHint().width())
        return hint

    def eventFilter(self, obj, ev):                # obsah se změnil (jiný kanál) → nová šířka
        if obj is self.widget() and ev.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()
        return super().eventFilter(obj, ev)


class FinderDialog(QDialog):
    """Nejlepší frekvence pro spoj: všechny středy po 5 MHz pro zvolenou šířku kanálu.

    Uspořádané jako hlavní okno: nahoře lišta s volbami (šířka kanálu; signál spoje a počet proudů
    jen pro odhad SINR a rychlosti) a výsledkem, pod ní graf rušení přes celé pásmo s pásem
    nepřekrývajících se kanálů, jejich seznam od nejlepšího a podrobnosti vybraného kanálu.
    Kanál se vybírá v seznamu nebo kliknutím do grafu a zvýrazní se i v hlavním okně.
    Počítá se ve vlákně, aby se grafy v hlavním okně při plném waterfallu nezasekávaly."""
    scanned = Signal(int, object, object)          # číslo výpočtu, výsledky, (snímky, sekundy)
    _table_vp = None                               # viewport seznamu (pro eventFilter)

    def __init__(self, win: "MainWindow"):
        super().__init__(win)
        self.win = win
        self.setWindowTitle(tr("Best frequency finder – AirViewer"))
        self.setStyleSheet(FINDER_STYLE)
        st = QSettings("AirViewer", "AirViewer")
        self._results: dict[float, list[finder.Candidate]] = {}
        self._cands: list[finder.Candidate] = []          # všechny středy pro zvolenou šířku, od nejlepšího
        self._by_key: dict[float, finder.Candidate] = {}
        self._options: list[finder.Candidate] = []        # nepřekrývající se kanály, od nejlepšího
        self._boxes: list[StripBox] = []
        self._pinned: float | None = None                 # vybraný střed (seznam / klik do grafu)
        self._ylim: tuple[float, float] | None = None
        self._xspan: tuple[float, float] | None = None
        self._frames_done = -1
        self._span = (0, 0.0)
        self._info = ""
        self._job = 0
        self._running = self._again = False
        self.scanned.connect(self._on_scanned)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._build_bar(st))
        self.split_v = QSplitter(Qt.Orientation.Vertical)
        self.split_h = QSplitter(Qt.Orientation.Horizontal)
        for sp in (self.split_v, self.split_h):
            sp.setChildrenCollapsible(False)
            sp.setHandleWidth(3)
        self.split_v.addWidget(self._build_chart())
        self.split_h.addWidget(self._build_list())
        self.split_h.addWidget(self._build_details())
        self.split_v.addWidget(self.split_h)
        self.split_v.setSizes([300, 340])
        self.split_h.setSizes([590, 390])
        lay.addWidget(self.split_v, 1)
        lay.addWidget(self._build_bottom())

        # Windows nechá okno hledání zvětšit na celou obrazovku (malé displeje, velké písmo)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        geo = st.value("finder_geometry")
        # obnova se nepovede po změně monitoru / měřítka – pak výchozí velikost podle obrazovky
        # a rozdělení oken z velkého monitoru se nepoužije
        if geo and self.restoreGeometry(geo):
            for sp, key in ((self.split_v, "finder_split_v"), (self.split_h, "finder_split_h")):
                if st.value(key):
                    sp.restoreState(st.value(key))
        else:
            fit_default_size(self, 1000, 700)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self._show()

    # ------------------------------------------------------------ stavba
    def _build_bar(self, st: QSettings) -> QWidget:
        self.seg_width = SegmentedButtons([(f"{w:g}", w, "") for w in finder.WIDTHS],
                                          float(st.value("finder_width", 20.0)))
        self.seg_width.changed.connect(self._width_changed)
        self.sp_signal = QSpinBox()
        self.sp_signal.setRange(-95, -20)
        self.sp_signal.setSuffix(" dBm")
        self.sp_signal.setValue(int(st.value("finder_signal", -65)))
        self.sp_signal.setToolTip(tr("Signal of your link as airOS shows it (Signal / RSSI).\n"
                                     "Used only for the SINR and data-rate estimate."))
        self.sp_signal.valueChanged.connect(self._link_changed)
        self.seg_streams = SegmentedButtons([("1×1", 1, tr("1 stream (1×1)")),
                                             ("2×2", 2, tr("2 streams (2×2 MIMO)"))],
                                            int(st.value("finder_streams", 2)))
        self.seg_streams.changed.connect(self._link_changed)
        self.lbl_best = QLabel()
        font = self.lbl_best.font()
        font.setBold(True)
        self.lbl_best.setFont(font)

        bar = QFrame()
        bar.setObjectName("infobar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(8, 4, 8, 4)
        h.setSpacing(6)
        h.addWidget(QLabel(tr("Channel width:")))
        h.addWidget(self.seg_width)
        h.addWidget(QLabel("MHz"))
        h.addSpacing(6)
        h.addWidget(_vline())
        h.addSpacing(6)
        h.addWidget(QLabel(tr("Link signal:")))
        h.addWidget(self.sp_signal)
        h.addSpacing(10)
        h.addWidget(QLabel(tr("Radio:")))
        h.addWidget(self.seg_streams)
        h.addStretch(1)
        h.addWidget(self.lbl_best)
        return bar

    def _build_chart(self) -> QWidget:
        self.plot = make_plot(tr("Level (dBm)"), 30)
        self.plot.setMinimumHeight(110)
        pi = self.plot.getPlotItem()
        pi.setLabel("bottom", tr("Centre frequency (MHz)"), color="#e6e6e6")
        self.vb = pi.getViewBox()
        self.region = pg.LinearRegionItem(movable=False, brush=pg.mkBrush(COL_HIGHLIGHT),
                                          pen=pg.mkPen(255, 255, 255, 160))
        self.region.setZValue(-10)
        self.c_noise = pg.PlotDataItem(pen=pg.mkPen(COL_FIND_NOISE, style=Qt.PenStyle.DashLine))
        self.c_med = pg.PlotDataItem(pen=pg.mkPen(COL_FIND_MED, width=1.2))
        self.c_p90 = pg.PlotDataItem(pen=pg.mkPen(COL_FIND_P90, width=1.6))
        self.fill = pg.FillBetweenItem(self.c_noise, self.c_p90, brush=pg.mkBrush(COL_FIND_FILL))
        for item in (self.region, self.fill, self.c_noise, self.c_med, self.c_p90):
            self.plot.addItem(item)
        self.strip = OptionStrip()
        self.cursor = pg.InfiniteLine(angle=90, movable=False,
                                      pen=pg.mkPen(255, 255, 255, 150, style=Qt.PenStyle.DashLine))
        self.cursor.setZValue(10)
        self.msg = pg.TextItem(color=(170, 170, 170), anchor=(0.5, 0.5))
        for item in (self.strip, self.cursor, self.msg):
            self.plot.addItem(item, ignoreBounds=True)
        self.region.hide()
        self.cursor.hide()
        self.vb.sigRangeChanged.connect(self.strip.view_changed)
        self.vb.sigResized.connect(self.strip.view_changed)
        self.vb.sigResized.connect(self._fit_y)
        self.plot.scene().sigMouseMoved.connect(self._on_hover)
        self.plot.scene().sigMouseClicked.connect(self._on_click)
        self.plot.installEventFilter(self)
        legend = SeriesLegend([("line", COL_FIND_P90, tr("90 % of time below")),
                               ("line", COL_FIND_MED, tr("Typical (median)")),
                               ("line", COL_FIND_NOISE, tr("Noise")), ("box", COL_CHANNELS, tr("Channels"))])
        legend.toggled.connect(self._toggle_series)
        self.chart_panel = Panel("", legend, self.plot)
        return self.chart_panel

    @staticmethod
    def _align(col: int):
        horiz = Qt.AlignmentFlag.AlignLeft if col == 0 else Qt.AlignmentFlag.AlignRight
        return horiz | Qt.AlignmentFlag.AlignVCenter

    def _build_list(self) -> QWidget:
        heads = ("#", tr("Centre"), tr("Channel"), tr("Interference\n90 % below"), tr("Busy"),
                 tr("SINR\n90 % of time"), tr("Est. rate\n90 % of time"))
        tips = ("", "", "",
                tr("Interference plus noise in the channel stays below this level 90 % of the time.\n"
                   "The list is sorted by it."),
                tr("Share of time when the level in the channel is more than 10 dB above the noise floor\n"
                   "(since the data was last cleared) – the same figure as in the channel strip."),
                tr("Your link signal minus the interference level that is not exceeded 90 % of the time."),
                tr("Rough 802.11n PHY rate at that SINR (airMAX M)."))
        t = self.table = QTableWidget(0, len(heads))
        t.setObjectName("finderTable")
        for col, (text, tip) in enumerate(zip(heads, tips)):
            item = QTableWidgetItem(text)
            item.setTextAlignment(self._align(col))
            item.setToolTip(tip)
            t.setHorizontalHeaderItem(col, item)
        vh = t.verticalHeader()
        vh.hide()
        vh.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        vh.setDefaultSectionSize(22)
        t.setShowGrid(False)
        t.setWordWrap(False)
        t.setIconSize(QSize(10, 10))
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        hdr = t.horizontalHeader()
        # šířky sloupců jednou po naplnění (_fit_columns); ResizeToContents by při každé změně buňky
        # přeměřil celý sloupec – při 235 řádcích (5 MHz) to za běhu trvalo přes 10 s
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        hdr.setHighlightSections(False)
        hdr.setSectionsClickable(False)
        self._col_widths: list[int] = []
        self._fit_columns()
        self._table_vp = t.viewport()              # při změně šířky se znovu rozdělí volné místo
        self._table_vp.installEventFilter(self)
        t.itemSelectionChanged.connect(self._on_table_select)
        self.scale = ColorScale(tr("Above noise (dB):"), OCC_LUT, 0, EXCESS_MAX_DB)
        self.scale.setMinimumWidth(220)
        self.list_panel = Panel("", self.scale, t)
        return self.list_panel

    def _build_details(self) -> QWidget:
        body = QWidget()
        body.setObjectName("details")
        g = QGridLayout(body)
        g.setContentsMargins(12, 10, 12, 10)
        g.setHorizontalSpacing(18)
        g.setVerticalSpacing(5)
        self.d: dict[str, QLabel] = {}

        def text(s: str, role: str = "") -> QLabel:
            lbl = QLabel(s)
            if role:
                lbl.setProperty("role", role)
            return lbl

        def value(name: str, bold: bool = False) -> QLabel:
            lbl = text("–")
            lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            if bold:
                font = lbl.font()
                font.setBold(True)
                lbl.setFont(font)
            self.d[name] = lbl
            return lbl

        row = 0
        for name, key in (("range", tr("Occupies")), ("busy", tr("Busy")), ("peak", tr("Peak")), ("dfs", "DFS")):
            g.addWidget(text(key, "key"), row, 0)
            g.addWidget(value(name), row, 1, 1, 2)
            row += 1
        g.setRowMinimumHeight(row, 8)
        row += 1
        g.addWidget(text(tr("Typical"), "key"), row, 1)
        g.addWidget(text(tr("90 % of time"), "key"), row, 2)
        row += 1
        for name, key in (("level", tr("Interference")), ("excess", tr("Above noise")), ("sinr", "SINR"),
                          ("rate", tr("Est. rate")), ("mod", tr("Modulation")), ("mcs", "MCS")):
            g.addWidget(text(key, "key"), row, 0)
            g.addWidget(value(name + "0", name == "rate"), row, 1)
            g.addWidget(value(name + "1", name == "rate"), row, 2)
            row += 1
        g.setRowMinimumHeight(row, 8)
        note = self.d["note"] = text("", "note")
        note.setWordWrap(True)
        g.addWidget(note, row + 1, 0, 1, 4)
        g.setRowStretch(row + 2, 1)
        g.setColumnStretch(3, 1)
        spacer = QWidget()
        spacer.setFixedHeight(self.scale.sizeHint().height())      # záhlaví stejně vysoké jako u seznamu
        # na nízké obrazovce se podrobnosti posouvají – okno pak jde zmenšit na výšku obrazovky
        scroll = _DetailsScroll()
        scroll.setObjectName("detailsScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        scroll.viewport().setAutoFillBackground(False)
        self.details_panel = Panel("", spacer, scroll)
        return self.details_panel

    def _build_bottom(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("bottombar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(8, 4, 8, 5)
        self.lbl_status = ElidedLabel()
        btn = QPushButton(tr("Close"))
        btn.setAutoDefault(False)
        btn.clicked.connect(self.close)
        h.addWidget(self.lbl_status, 1)
        h.addWidget(btn)
        return bar

    # ------------------------------------------------------------ výpočet (ve vlákně)
    def refresh(self, force: bool = False) -> None:
        if self._running:
            self._again = self._again or force
            return
        m = self.win.model
        if not force and m.count == self._frames_done:
            return
        self._frames_done = m.count
        rng = self.win.range_mhz
        self._job += 1
        if rng is None or m.n == 0 or m.floor is None or m.filled < finder.MIN_FRAMES:
            self._results, self._span = {}, (0, 0.0)
            self._show()
            return
        rows, ts = m.waterfall()
        if rows.base is not None:                  # pohled do bufferu, do kterého model dál zapisuje
            rows = rows.copy()
        args = (rows, rng[0], rng[1], m.floor, m.nodata, m.busy.copy(), m.samples.copy())
        self._running = True
        threading.Thread(target=self._scan, args=(self._job, args, (len(rows), float(ts[-1] - ts[0]))),
                         name="finder", daemon=True).start()
        if not self._results:
            self._show()                           # „Počítám…“

    def _scan(self, job: int, args, span) -> None:
        try:
            res = finder.scan(*args)
        except Exception:                          # noqa: BLE001 – výsledek se neukáže, chyba jde do logu
            sys.excepthook(*sys.exc_info())
            res = {}
        try:
            self.scanned.emit(job, res, span)
        except RuntimeError:                       # okno mezitím zaniklo
            pass

    def _on_scanned(self, job: int, res, span) -> None:
        self._running = False
        if job == self._job:
            self._results, self._span = res, span
            self._show()
        if self._again:
            self._again = False
            self.refresh(force=True)

    # ------------------------------------------------------------ zobrazení
    def _width(self) -> float:
        return float(self.seg_width.value())

    @staticmethod
    def _key(f: float) -> float:
        return round(float(f), 3)

    @staticmethod
    def _mhz(f: float) -> str:
        return fmt_num(f, 0 if f == int(f) else 1)

    def _channel(self, f: float) -> int | None:
        return self.win._channel_at(f)

    def _ch_text(self, f: float) -> str:
        ch = self._channel(f)
        return tr(" (channel {ch})", ch=ch) if ch is not None else ""

    def _rate(self, c: finder.Candidate, level: float) -> finder.Rate | None:
        return finder.estimate_rate(self.sp_signal.value() - level, c.width, int(self.seg_streams.value()))

    @staticmethod
    def _mbps(r: finder.Rate) -> str:
        return f"{fmt_num(r.mbps, 0 if r.mbps >= 10 else 1)} Mbit/s"

    def _show(self) -> None:
        width = self._width()
        self.chart_panel.title.setText(tr("Interference and noise in a {w} MHz channel", w=f"{width:g}"))
        self.list_panel.title.setText(tr("Best non-overlapping {w} MHz channels", w=f"{width:g}"))
        cands = self._cands = self._results.get(width, [])
        self._by_key = {self._key(c.center): c for c in cands}
        # seznam, pás i „Nejlepší“ jen z kanálů v bezlicenčních pásmech (graf ukazuje celý rozsah)
        self._options = finder.distinct(finder.recommendable(cands))
        self._boxes = [StripBox(i + 1, c.center, c.width, excess_color(c.excess))
                       for i, c in enumerate(self._options)]
        if not cands:
            self._show_empty(width)
            return
        self.msg.hide()
        by_freq = sorted(cands, key=lambda c: c.center)
        x = np.array([c.center for c in by_freq])
        self.c_noise.setData(x, np.array([c.noise for c in by_freq]))
        self.c_med.setData(x, np.array([c.median for c in by_freq]))
        self.c_p90.setData(x, np.array([c.p90 for c in by_freq]))
        self.fill.setVisible(self.c_p90.isVisible())         # skrytá jen legendou
        lo = 5 * np.floor((min(c.noise for c in by_freq) - 3) / 5)     # po 5 dB – osa neposkakuje
        hi = 5 * np.ceil((max(c.p90 for c in by_freq) + 3) / 5)
        self._ylim = (float(lo), float(hi))
        rng = self.win.range_mhz or (float(x[0] - width / 2), float(x[-1] + width / 2))
        if self._xspan != rng:
            self._xspan = rng
            self.vb.setLimits(xMin=rng[0], xMax=rng[1], minXRange=min(10.0, rng[1] - rng[0]))
            self.vb.setXRange(*rng, padding=0)
        self._fit_y()

        best = self._options[0]
        self.lbl_best.setText(tr("Best: {f} MHz{ch}", f=fmt_num(best.center), ch=self._ch_text(best.center)))
        if self._pinned not in self._by_key:
            self._pinned = self._key(best.center)
        self._fill_table()
        self._apply_selection()
        frames, secs = self._span
        self._info = tr("Last {n} frames ({t}), centre frequencies in 5 MHz steps. Rough estimate – check that "
                        "the frequency is allowed in your country.", n=frames, t=fmt_duration(secs))
        if not self.cursor.isVisible():
            self.lbl_status.setText(self._info)

    def _show_empty(self, width: float) -> None:
        for curve in (self.c_p90, self.c_med, self.c_noise):
            curve.setData([], [])
        self.fill.hide()                    # prázdná křivka si nechává starou cestu, výplň by zůstala
        self.strip.set_data([], None)
        self.region.hide()
        self.table.setRowCount(0)
        self._pinned = None
        self._set_details(None)
        self.lbl_best.setText(tr("Best: –"))
        m = self.win.model
        if self._running:
            text = tr("Calculating…")
        elif self._results:
            text = tr("A {w} MHz channel does not fit into the scanned range.", w=f"{width:g}")
        elif m.n == 0:
            text = tr("Waiting for data…")
        else:
            text = tr("Collecting data… {n} of {min} frames", n=min(m.filled, finder.MIN_FRAMES),
                      min=finder.MIN_FRAMES)
        # prázdný graf přes skenovaný rozsah (jako grafy hlavního okna), ne výchozí 0–1
        rng = self.win.range_mhz or tuple(self.win.pw_wf.getPlotItem().getViewBox().viewRange()[0])
        if self._xspan != rng:
            self._xspan = rng
            self.vb.setLimits(xMin=rng[0], xMax=rng[1], minXRange=min(10.0, rng[1] - rng[0]))
            self.vb.setXRange(*rng, padding=0)
        self._ylim = self._ylim or (-100.0, -40.0)
        self._fit_y()
        self.msg.setText(text)
        self.msg.setPos((rng[0] + rng[1]) / 2, sum(self._ylim) / 2)
        self.msg.show()
        self._info = text
        self.lbl_status.setText(text)
        if self.isVisible():
            self.win.set_highlight(None)

    def _fit_y(self, *_) -> None:
        """Rozsah osy y podle dat a místo dole pro pás kanálů (ten má pevnou výšku v pixelech)."""
        if self._ylim is None:
            return
        lo, hi = self._ylim
        if self.strip.isVisible():
            px = OptionStrip.HEIGHT + 4
            lo -= (hi - lo) * px / max(self.vb.height() - px, 40.0)
        self.vb.setYRange(lo, hi, padding=0)

    def _fill_table(self) -> None:
        t = self.table
        sig = self.sp_signal.value()
        t.blockSignals(True)
        t.setRowCount(len(self._options))
        for r, c in enumerate(self._options):
            rate = self._rate(c, c.p90)
            ch = self._channel(c.center)
            vals = (str(r + 1), f"{fmt_num(c.center)} MHz", "–" if ch is None else str(ch),
                    f"{fmt_num(c.p90, 1)} dBm", f"{fmt_num(c.busy * 100, 1)} %", f"{fmt_num(sig - c.p90, 0)} dB",
                    self._mbps(rate) if rate else tr("no link"))
            for col, text in enumerate(vals):
                item = t.item(r, col)
                if item is None:
                    item = QTableWidgetItem()
                    item.setTextAlignment(self._align(col))
                    t.setItem(r, col, item)
                item.setText(text)
                item.setData(Qt.ItemDataRole.UserRole, c.center)
            t.item(r, 0).setData(Qt.ItemDataRole.DecorationRole, excess_color(c.excess))
            t.item(r, 6).setData(Qt.ItemDataRole.ForegroundRole, None if rate else QColor(140, 140, 140))
        self._fit_columns()
        t.blockSignals(False)

    def _fit_columns(self) -> None:
        """Změří sloupce podle obsahu a roztáhne je na šířku tabulky."""
        t = self.table
        t.resizeColumnsToContents()
        self._col_widths = [t.columnWidth(i) for i in range(t.columnCount())]
        self._spread_columns()

    def _spread_columns(self) -> None:
        """Volné místo vpravo rozdělí rovným dílem mezi číselné sloupce (ty jsou zarovnané doprava,
        mezery mezi hodnotami tak zůstanou stejné); když se tabulka nevejde, má sloupce podle obsahu."""
        t, w = self.table, self._col_widths
        free = max(t.viewport().width() - sum(w), 0)
        extra, rest = divmod(free, len(w) - 1)
        for i, width in enumerate(w):
            t.setColumnWidth(i, width if i == 0 else width + extra + (i <= rest))

    def _apply_selection(self, scroll: bool = False) -> None:
        """Vybraný kanál: pás v grafu, rámeček v pásu kanálů, řádek seznamu, podrobnosti, hlavní okno."""
        c = self._by_key.get(self._pinned)
        if c is None:
            return
        n = next((i + 1 for i, o in enumerate(self._options) if o is c), None)
        self.region.setRegion((c.lo, c.hi))
        self.region.show()
        self.strip.set_data(self._boxes, self._boxes[n - 1] if n else None)
        t = self.table
        t.blockSignals(True)
        if n:
            t.selectRow(n - 1)
            if scroll:
                t.scrollToItem(t.item(n - 1, 0))
        else:
            t.clearSelection()
        t.blockSignals(False)
        self._set_details(c, n)
        if self.isVisible():
            self.win.set_highlight((c.lo, c.hi))

    def _set_details(self, c: finder.Candidate | None, n: int | None = None) -> None:
        d = self.d
        if c is None:
            self.details_panel.title.setText(tr("Selected channel"))
            for lbl in d.values():
                lbl.setText("–")
            d["note"].setText("")
            return
        name = f"{fmt_num(c.center)} MHz{self._ch_text(c.center)}"
        self.details_panel.title.setText(f"#{n} – {name}" if n else name)
        d["range"].setText(f"{self._mhz(c.lo)}–{self._mhz(c.hi)} MHz")
        d["busy"].setText(tr("{p} % of the time", p=fmt_num(c.busy * 100, 1)))
        d["peak"].setText(f"{fmt_num(c.mx)} dBm")
        dfs = finder.dfs_band(c.lo, c.hi)
        d["dfs"].setText(tr("yes ({lo}–{hi} MHz)", lo=fmt_num(dfs[0]), hi=fmt_num(dfs[1])) if dfs else tr("no"))
        sig = self.sp_signal.value()
        for i, level in enumerate((c.median, c.p90)):
            rate = self._rate(c, level)
            d[f"level{i}"].setText(f"{fmt_num(level, 1)} dBm")
            d[f"excess{i}"].setText(f"{fmt_num(max(0.0, level - c.noise), 1)} dB")
            d[f"sinr{i}"].setText(f"{fmt_num(sig - level)} dB")
            d[f"rate{i}"].setText(self._mbps(rate) if rate else tr("no link"))
            d[f"mod{i}"].setText(rate.modulation if rate else "–")
            d[f"mcs{i}"].setText(str(rate.mcs) if rate else "–")
        radio = "1×1" if self.seg_streams.value() == 1 else "2×2 MIMO"
        note = tr("Estimate for signal {sig} dBm, {radio}.", sig=sig, radio=radio)
        if not c.allowed:
            note = tr("Outside the licence-free bands (2400–2483.5, 5150–5350 and 5470–5875 MHz).") + "\n" + note
        d["note"].setText(note)

    # ------------------------------------------------------------ ovládání
    def _width_changed(self, width) -> None:
        QSettings("AirViewer", "AirViewer").setValue("finder_width", width)
        self._pinned = None
        self._show()
        self.table.scrollToTop()

    def _link_changed(self, *_) -> None:
        st = QSettings("AirViewer", "AirViewer")
        st.setValue("finder_signal", self.sp_signal.value())
        st.setValue("finder_streams", self.seg_streams.value())
        self._show()

    def _toggle_series(self, i: int, on: bool) -> None:
        (self.c_p90, self.c_med, self.c_noise, self.strip)[i].setVisible(on)
        if i == 0:
            self.fill.setVisible(on and bool(self._cands))
        elif i == 3:
            self._fit_y()

    def _on_table_select(self) -> None:
        items = self.table.selectedItems()
        if items:
            self._pinned = self._key(items[0].data(Qt.ItemDataRole.UserRole))
            self._apply_selection()

    def _nearest(self, fx: float) -> finder.Candidate | None:
        return min(self._cands, key=lambda c: abs(c.center - fx)) if self._cands else None

    def _on_hover(self, pos) -> None:
        if not self._cands or not self.vb.sceneBoundingRect().contains(pos):
            self._hover_off()
            return
        c = self._nearest(self.vb.mapSceneToView(pos).x())
        self.cursor.setPos(c.center)
        self.cursor.show()
        self.lbl_status.setText(tr("{f} MHz{ch}: 90 % of time below {p90} dBm, typically {med} dBm, busy {busy} %",
                                   f=fmt_num(c.center), ch=self._ch_text(c.center), p90=fmt_num(c.p90, 1),
                                   med=fmt_num(c.median, 1), busy=fmt_num(c.busy * 100, 1)))

    def _hover_off(self) -> None:
        if self.cursor.isVisible():
            self.cursor.hide()
            self.lbl_status.setText(self._info)

    def _on_click(self, ev) -> None:
        if ev.button() != Qt.MouseButton.LeftButton or not self.vb.sceneBoundingRect().contains(ev.scenePos()):
            return
        if ev.double():
            if self._xspan:
                self.vb.setXRange(*self._xspan, padding=0)
            return
        c = self._nearest(self.vb.mapSceneToView(ev.scenePos()).x())
        if c is not None:
            self._pinned = self._key(c.center)
            self._apply_selection(scroll=True)

    def eventFilter(self, obj, ev):
        kind = ev.type()                           # filtr dostává události už během stavby okna
        if kind == QEvent.Type.Leave and obj is self.plot:
            self._hover_off()
        elif kind == QEvent.Type.Resize and obj is self._table_vp:
            self._spread_columns()
        return super().eventFilter(obj, ev)

    def showEvent(self, ev):
        super().showEvent(ev)
        if ev.spontaneous():                       # obnovení z minimalizace
            return
        self.timer.start(2000)
        self.refresh(force=True)
        c = self._by_key.get(self._pinned)
        if c is not None:
            self.win.set_highlight((c.lo, c.hi))
        self.table.setFocus()

    def done(self, r):
        """Zavření (Close, Esc, křížek i zavření hlavního okna) – zastaví obnovu a uloží rozvržení."""
        self.timer.stop()
        self._hover_off()
        self.win.set_highlight(None)
        st = QSettings("AirViewer", "AirViewer")
        st.setValue("finder_geometry", self.saveGeometry())
        st.setValue("finder_split_v", self.split_v.saveState())
        st.setValue("finder_split_h", self.split_h.saveState())
        super().done(r)


def _same_file(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:                                # soubor (zatím) neexistuje
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def save_frames(path: str, rows: np.ndarray, ts: np.ndarray, config_raw: str | None,
                range_hz: tuple[float, float]) -> int:
    """Uloží nasbírané snímky jako nahrávku .dat (přehraje ji Play recording); vrátí počet snímků."""
    t0 = float(ts[0]) if len(ts) else time.time()
    with open(path, "w", encoding="ascii", errors="replace", newline="\n") as fh:
        if config_raw:
            fh.write(f"{t0}\x01CONFIGURATION: {config_raw}\n")
        fh.write(f"{t0}\x01{format_range(*range_hz)}\n")
        for i, (row, t) in enumerate(zip(rows, ts)):
            fh.write(f"{float(t)}\x01{format_frame(i, row)}\n")
    return len(rows)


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
    current: MainWindow | None = None     # okno se při změně jazyka nahradí novým
    _errors_pending = 0                   # naplánovaná nebo otevřená okna s chybou
    _dialog_after_errors = None           # (okno, argumenty) dialogu připojení otevřeného po nich
    _connect_dlg = None                   # právě otevřený dialog připojení (nejvýš jeden)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(tr("AirViewer – airView spectrum analyzer"))
        self.setWindowIcon(make_icon())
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
        self._sink: BridgeSink | None = None
        self._device_text = ""
        self.last_conn = None
        self.model = SpectrumModel()
        self.range_mhz: tuple[float, float] | None = None
        self.devcfg: dict = {}
        self._ch_freqs = self._ch_nums = None
        self.frame_times: deque[float] = deque(maxlen=40)
        self.dirty = False
        self._had_error = False
        self.log_dialog = LogDialog(self)
        self.finder_dialog: FinderDialog | None = None
        self.recorder: Recorder | None = None
        self._rec_frames = 0
        self._rec_t0 = 0.0
        self._range_hz: tuple[float, float] | None = None
        self._highlights: list[pg.LinearRegionItem] = []

        self._build_ui()
        self._build_menu()

        self.render_timer = QTimer(self)
        self.render_timer.timeout.connect(self._render)
        self.render_timer.start(100)
        self.fps_timer = QTimer(self)
        self.fps_timer.timeout.connect(self._update_fps)
        self.fps_timer.start(1000)

        st = QSettings("AirViewer", "AirViewer")
        geo = st.value("geometry")
        if not (geo and self.restoreGeometry(geo)):     # první spuštění / jiný monitor či měřítko
            fit_default_size(self, 1280, 900, center=True)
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
        self.lbl_device = ElidedLabel(tr("Device: not connected"), min_width=BAR_LABEL_MIN)
        self.lbl_frames = CounterLabel(tr("Frames: {n}", n=0), tr("Frames: {n}", n=99999))
        self.lbl_fps = CounterLabel(f"FPS: {fmt_num(0, 1)}", f"FPS: {fmt_num(99.9, 1)}")
        self.lbl_best = ElidedLabel(tr("Quietest channel: –"), tr(
            "Channel with the smallest share of time when the level within ±10 MHz of its centre\n"
            "is more than 10 dB above the noise floor (ties: lower average level).\n"
            "Preferred are channels inside the licence-free bands whose whole ±10 MHz window is scanned.\n"
            "Marked with a white frame in the channel strip of the Real-time View."), min_width=BAR_LABEL_MIN)
        for i, w in enumerate((self.lbl_device, self.lbl_frames, self.lbl_fps, self.lbl_best)):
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
        rl.addWidget(QLabel(tr("Range from")))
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
        rl.addWidget(QLabel(tr("to")))
        rl.addWidget(self.sp_to)
        self.btn_apply = QPushButton(tr("Apply"))
        self.btn_apply.setToolTip(tr("Switches scanning to the entered range (Enter in the range field)"))
        self.btn_apply.clicked.connect(lambda: self.apply_range())
        rl.addWidget(self.btn_apply)
        self.menu_presets = QMenu(self)
        btn_presets = QToolButton()
        btn_presets.setText(tr("Presets"))
        btn_presets.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        btn_presets.setMenu(self.menu_presets)
        rl.addWidget(btn_presets)
        self._build_presets({})
        self.range_box.setEnabled(False)
        h.addWidget(self.range_box)

        h.addStretch(1)
        # F9 nesmí zvětšit minimální šířku okna (maximalizované by přetáhlo přes okraj): tlačítko
        # má stejnou šířku pro oba texty a místo pro ukazatel nahrávání uvolní popisky zařízení
        # a nejklidnějšího kanálu (při nahrávání se smějí zkrátit úplně); ukazatel se při
        # nedostatku místa zkrátí na čas („● REC 12:34“, při velkém písmu až „● 12:34“)
        self._bar = h
        self.lbl_rec = ElidedLabel("", min_width=0)
        font = self.lbl_rec.font()
        font.setBold(True)
        self.lbl_rec.setFont(font)
        self.lbl_rec.setStyleSheet("color:#c00000;")
        self.lbl_rec.hide()
        # popisky zařízení a nejklidnějšího kanálu uvolní při nahrávání místo pro zkrácený ukazatel
        fm = self.lbl_rec.fontMetrics()      # číslice nemusí být stejně široké – nejširší z nich
        need = max(fm.horizontalAdvance(REC_SAMPLE.format(d=d)) for d in "0123456789") + 2 + max(h.spacing(), 0)
        self._bar_label_min = max(BAR_LABEL_MIN, (need + 1) // 2)
        for lbl in (self.lbl_device, self.lbl_best):
            lbl.set_min_width(self._bar_label_min)
        h.addWidget(self.lbl_rec)
        self.btn_rec = QPushButton(tr("■ Stop"))
        stop_w = self.btn_rec.sizeHint().width()
        self.btn_rec.setText(tr("● Record"))
        self.btn_rec.setMinimumWidth(max(stop_w, self.btn_rec.sizeHint().width()))
        self.btn_rec.setToolTip(tr("Start / stop recording the incoming data to a .dat file (F9)"))
        self.btn_rec.clicked.connect(self.toggle_recording)
        h.addWidget(self.btn_rec)
        btn_find = QPushButton(tr("Best frequency…"))
        btn_find.setToolTip(tr("Finds the quietest centre frequency for a 5/10/20/40 MHz link (Ctrl+B)"))
        btn_find.clicked.connect(self.show_finder)
        h.addWidget(btn_find)
        self.btn_reset = QPushButton(tr("Clear data"))
        self.btn_reset.setToolTip(tr("Clears the waterfall, histogram, average and maximum"))
        self.btn_reset.clicked.connect(self.reset_data)
        h.addWidget(self.btn_reset)
        v.addWidget(bar)

        # Waterfall
        self.pw_wf = make_plot(tr("Elapsed time (min)"), 28)
        self.img_wf = pg.ImageItem(autoDownsample=True)
        self.pw_wf.addItem(self.img_wf)
        # Waveform (histogram)
        self.pw_hist = make_plot(tr("Level (dBm)"), 34)
        self.img_hist = pg.ImageItem()
        self.pw_hist.addItem(self.img_hist)
        # Real-time
        self.pw_rt = make_plot(tr("Level (dBm)"), 34)
        self.c_avg = pg.PlotDataItem(pen=pg.mkPen(COL_AVERAGE, width=1), fillLevel=PMIN,
                                     brush=pg.mkBrush(COL_AVERAGE))
        self.c_cur = pg.PlotDataItem(pen=pg.mkPen(COL_CURRENT, width=1))
        self.c_max = pg.PlotDataItem(pen=pg.mkPen(COL_MAXIMUM, width=1.5))
        self.series = [self.c_cur, self.c_avg, self.c_max]
        for z, item in ((1, self.c_avg), (2, self.c_cur), (3, self.c_max)):
            item.setZValue(z)
            self.pw_rt.addItem(item)
        self.ch_strip = ChannelStrip()
        self.pw_rt.addItem(self.ch_strip, ignoreBounds=True)
        vb_rt = self.pw_rt.getPlotItem().getViewBox()
        vb_rt.sigRangeChanged.connect(self.ch_strip.view_changed)
        vb_rt.sigResized.connect(self.ch_strip.view_changed)
        self._plan_range = None
        self._plan: list[ChannelInfo] = []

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

        self.scale_power = ColorScale(tr("Power (dBm):"), POWER_LUT, *POWER_LEVELS)
        self.scale_hits = ColorScale(tr("Hit count:"), HITS_LUT, 0, 10, integer=True)
        self.legend_rt = SeriesLegend([("line", COL_CURRENT, tr("Current")), ("box", COL_AVERAGE, tr("Average")),
                                       ("line", COL_MAXIMUM, "Maximum"), ("box", COL_CHANNELS, tr("Channels"))])
        self.legend_rt.toggled.connect(lambda i, on: (self.series + [self.ch_strip])[i].setVisible(on))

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
        # poslední zpráva – přechod myší přes menu ji ve stavovém řádku smaže (při změně jazyka)
        self._status_text = ""
        self.statusBar().messageChanged.connect(self._remember_status)
        self.statusBar().showMessage(tr("Not connected"))

    def _build_menu(self):
        mb = self.menuBar()
        m_file = mb.addMenu(tr("&File"))
        self._act(m_file, tr("&Connect…"), lambda: self.open_connect_dialog(), "Ctrl+N")
        self._act(m_file, tr("&Reconnect"), self.reconnect, "F5")
        self._act(m_file, tr("&Disconnect"), self.disconnect_source, "Ctrl+D")
        m_file.addSeparator()
        self._act(m_file, tr("D&emo (simulated data)"), lambda: self.start("demo", None))
        self._act(m_file, tr("&Play recording…"), self._menu_replay, "Ctrl+O")
        self.act_rec = self._act(m_file, tr("S&tart recording"), self.toggle_recording, "F9")
        self._act(m_file, tr("Sa&ve collected data as recording…"), self.save_collected_dialog, "Ctrl+Shift+S")
        self._act(m_file, tr("Open debug &log folder"), self.open_log_dir)
        m_file.addSeparator()
        self._act(m_file, tr("&Save image…"), self.save_png_dialog, "Ctrl+S")
        m_file.addSeparator()
        self._act(m_file, tr("E&xit"), self.close, "Ctrl+Q")

        m_view = mb.addMenu(tr("&View"))
        self.panel_actions: list[QAction] = []
        for panel in self.panels:
            title = panel.findChild(QLabel, "panelTitle").text()
            act = QAction(title, self, checkable=True, checked=True)
            act.toggled.connect(panel.setVisible)
            m_view.addAction(act)
            self.panel_actions.append(act)
        m_view.addSeparator()
        self._act(m_view, tr("&Reset zoom"), self.reset_zoom, "Ctrl+0")
        self._act(m_view, tr("&Clear data"), self.reset_data, "Ctrl+R")
        self._act(m_view, tr("&Best frequency finder…"), self.show_finder, "Ctrl+B")
        m_view.addSeparator()
        self._act(m_view, tr("Communication &log…"), self.show_log, "Ctrl+L")
        m_view.addSeparator()
        m_lang = m_view.addMenu(tr("Lan&guage"))
        group = QActionGroup(self)
        for code, name in i18n.LANGUAGES.items():
            act = QAction(name, self, checkable=True, checked=code == i18n.language())
            act.triggered.connect(lambda _=False, c=code: self.change_language(c))
            group.addAction(act)
            m_lang.addAction(act)

        m_help = mb.addMenu(tr("&Help"))
        self._act(m_help, tr("&Controls"), self._help)
        self._act(m_help, tr("&About"), self._about)

    def _act(self, menu, text, slot, shortcut=None):
        act = QAction(text, self)
        if shortcut:
            act.setShortcut(QKeySequence(shortcut))
        act.triggered.connect(slot)
        menu.addAction(act)
        return act

    # ------------------------------------------------------------ zdroje
    def open_connect_dialog(self, state: dict | None = None, startup: bool = False) -> bool:
        """Při startu aplikace (`startup`) zavře zrušení dialogu celé okno.

        Dialog je jen jeden: když už je otevřený (třeba pod oknem s chybou), jen se vyzvedne."""
        if MainWindow._connect_dlg is not None:
            MainWindow._connect_dlg.raise_()
            MainWindow._connect_dlg.activateWindow()
            return False
        dlg = MainWindow._connect_dlg = ConnectDialog(self, state)
        try:
            accepted = dlg.exec() == QDialog.DialogCode.Accepted and dlg.kind
        finally:
            MainWindow._connect_dlg = None
        # okno mohlo být mezitím nahrazeno (změna jazyka) – výsledek patří tomu, které je teď hlavní
        win = self if MainWindow.current is None or MainWindow.current is self else MainWindow.current
        if not accepted:
            if startup:
                win.close()
            return False
        if dlg.kind == "language":
            win.change_language(dlg.arg, dialog_state=dlg.state(), startup=startup)
            return True
        win.start(dlg.kind, dlg.arg)
        return True

    def change_language(self, code: str, dialog_state: dict | None = None, startup: bool = False):
        """Uloží jazyk a nahradí okno novým, postaveným už v novém jazyce.

        Nové okno převezme běžící zdroj (nic se znovu nepřipojuje), nasbíraná data, nahrávání
        i pohled; rozpracovaný dialog připojení se otevře znovu se stejnými údaji."""
        if code == i18n.language() and dialog_state is None:
            return
        i18n.set_language(code)
        QSettings("AirViewer", "AirViewer").setValue("language", i18n.language())
        log_visible = self.log_dialog.isVisible()
        old_finder = self.finder_dialog if self.finder_dialog is not None and self.finder_dialog.isVisible() else None
        if old_finder is not None:
            old_finder.close()                     # uloží rozvržení – nové okno hledání ho převezme
        self._save_window_state()
        win = MainWindow()
        sink = win.adopt(self)
        try:
            win.show()
            MainWindow.current = win
            self.close()                           # zdroj i nahrávání už patří novému oknu
            QTimer.singleShot(5000, lambda w=self: w.deleteLater())
            if log_visible:
                win.show_log()
            if old_finder is not None:
                fd = win.finder_dialog = FinderDialog(win)
                fd._results, fd._span, fd._pinned = old_finder._results, old_finder._span, old_finder._pinned
                fd._show()
                win.show_finder()
        finally:
            # podržené události zdroje (i chyba s dialogem) až teď – do zobrazeného nového okna
            if sink is not None:
                sink.retarget(win.bridge, win.gen if sink is win._sink else -1)
        if dialog_state is not None:
            if MainWindow._errors_pending:         # dialog až po oknech s chybou, ne pod nimi
                MainWindow._dialog_after_errors = (win, (dialog_state, startup))
            else:
                QTimer.singleShot(0, lambda: win.open_connect_dialog(dialog_state, startup))

    def adopt(self, old: MainWindow) -> BridgeSink | None:
        """Převezme od nahrazovaného okna (změna jazyka) běžící zdroj, data, nahrávání a pohled.

        Vrátí podržený BridgeSink převzatého zdroje: jeho události čekají, dokud ho volající
        po výměně oken nepřesměruje (retarget) – nic se neztratí ani nepřehází."""
        held: list[BridgeSink] = []
        # staré okno zpracuje, co mu zdroj už poslal (konfigurace, rozsah, snímky ve frontě); přitom
        # může vzniknout nový zdroj (chybové okno → Připojit…) – pak se podrží a dočte i ten
        while True:
            if old.source is not None and old._sink is not None and old._sink not in held:
                old._sink.hold()                   # vlákno zdroje běží dál, nové události počkají
                held.append(old._sink)
            QApplication.sendPostedEvents(old, QEvent.Type.MetaCall)
            if old.source is None or old._sink is None or old._sink in held:
                break
        self.gen = old.gen + 1
        sink = None
        if old.source is not None and old._sink is not None:
            self.source, old.source = old.source, None
            self._sink, old._sink = old._sink, None
            sink = self._sink
        old.gen = self.gen + 1                     # co by ještě dorazilo starému oknu, se zahodí
        for stale in held:
            if stale is not sink:                  # zdroj, který mezitím skončil – zahodí se
                stale.retarget(old.bridge, -1)
        self.recorder, old.recorder = old.recorder, None
        self._rec_frames, self._rec_t0 = old._rec_frames, old._rec_t0
        self.last_conn = old.last_conn
        self._had_error = old._had_error
        self.model, self.frame_times = old.model, old.frame_times
        self.devcfg, self._range_hz = old.devcfg, old._range_hz
        self._ch_freqs, self._ch_nums = old._ch_freqs, old._ch_nums
        self.log_dialog.text.setPlainText(old.log_dialog.text.toPlainText())
        # texty od zdroje vznikly ve starém jazyce – přeloží se, pokud jde o známý text
        if old._device_text:
            self._on_device(self.gen, i18n.retranslate(old._device_text))
        else:
            self.lbl_device.setText(i18n.retranslate(old.lbl_device.text()))
        if "min_mhz" in self.devcfg:
            for sp in (self.sp_from, self.sp_to):
                sp.setRange(self.devcfg["min_mhz"], self.devcfg["max_mhz"])
        self._build_presets(self.devcfg)
        self._set_range_fields(old.sp_from.value(), old.sp_to.value())
        self.range_box.setEnabled(bool(self.source is not None and self.source.supports_range))
        self.range_mhz = old.range_mhz
        if self.range_mhz:
            for pw in self.plots.values():
                pw.getPlotItem().getViewBox().setLimits(xMin=self.range_mhz[0], xMax=self.range_mhz[1],
                                                        minXRange=1.0)
            self._set_x_range(*old.pw_wf.getPlotItem().getViewBox().viewRange()[0])
        for act, old_act in zip(self.panel_actions, old.panel_actions):
            act.setChecked(old_act.isChecked())
        for i, on in enumerate(old.legend_rt.visible):
            if not on:
                self.legend_rt.set_visible(i, False)
        msg = old.statusBar().currentMessage() or old._status_text
        if msg:
            self.statusBar().showMessage(i18n.retranslate(msg))
        self._update_rec_label()
        self.dirty = self.model.n > 0
        self._render()
        return sink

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
        # nahrávání běží dál přes Reconnect (F5) a nové připojení se stejnými údaji – zapíše se
        # znovu CONFIGURATION a SCAN RANGE; s jiným zdrojem (a při přehrávání) skončí
        keep_rec = self.recorder is not None and kind != "replay" and (kind, arg) == self.last_conn
        self.stop_source(keep_recording=keep_rec)
        rec_folder = ""
        self._range_hz = None
        self.gen += 1
        sink = self._sink = BridgeSink(self.bridge, self.gen)
        self.last_conn = (kind, arg)
        self.range_mhz = None
        self._had_error = False
        self.reset_data()
        self._device_text = ""
        self.lbl_device.setText(tr("Device: …"))
        if kind == "live":
            cfg: LiveConfig = arg
            stem = f"{re.sub(r'[^0-9A-Za-z.-]', '_', cfg.host)}-{_dt.datetime.now():%Y%m%d-%H%M%S}"
            notes = []
            rec_folder, cfg = cfg.record_path, dataclasses.replace(cfg, record_path="")
            for field, prefix, ext in (("debug_path", "airviewer", "log"),):
                folder = getattr(cfg, field)
                if not folder:
                    continue
                try:
                    os.makedirs(folder, exist_ok=True)
                    # vlastní soubor pro každé připojení – předchozí vlákno může ještě dobíhat
                    base = os.path.join(folder, f"{prefix}-{stem}")
                    for i in range(1, 1000):
                        path = f"{base}.{ext}" if i == 1 else f"{base}-{i}.{ext}"
                        try:
                            open(path, "x").close()
                            break
                        except FileExistsError:
                            continue
                except OSError as exc:
                    notes.append(tr("Cannot create a file in folder {folder}: {exc}", folder=folder, exc=exc))
                    path = ""
                cfg = dataclasses.replace(cfg, **{field: path})
            self.log_dialog.append(tr("=== Connecting to {host} ===", host=cfg.host))
            for note in notes:
                self.log_dialog.append(note)
            src = LiveSource(sink, cfg)     # zápis do ladicího logu může hned selhat (plný disk) – hlásí se sám
            if src.dbg is not None and src.dbg.failed is None:
                self.log_dialog.append(tr("Debug log (everything from the device): {path}", path=cfg.debug_path))
        elif kind == "demo":
            src = DemoSource(sink)
            self.log_dialog.append("=== Demo ===")
        else:
            path, speed = arg
            src = ReplaySource(sink, path, speed)
            self.log_dialog.append(tr("=== Playing {path} ===", path=path))
        self.devcfg = {}
        self._ch_freqs = self._ch_nums = None
        self.model.nodata = NODATA
        self._build_presets({})
        self.range_box.setEnabled(src.supports_range)
        self.source = src
        src.start()
        if kind == "live" and rec_folder:
            self.start_recording(rec_folder)

    def stop_source(self, keep_recording: bool = False) -> None:
        if not keep_recording:
            self.stop_recording()
        if self.source:
            src, self.source = self.source, None
            # na konec vlákna se nečeká: přihlášení / connect() nejde přerušit a okno by zamrzlo
            # až na 1,5 s; pozdní signály starého zdroje zahodí číslo generace, ladicí log
            # zavře vlákno samo
            src.stop()
        if self._sink is not None:
            self._sink.retarget(None, -1)          # vlákno může doběhnout i po zrušení okna
        self._sink = None
        self.gen += 1          # signály starého zdroje se ignorují
        self.range_box.setEnabled(False)

    def disconnect_source(self):
        if self.source:
            had_rec = self.recorder is not None
            self.stop_source()
            if not had_rec:                        # jinak zůstane „Záznam uložen / zahozen …“
                self.statusBar().showMessage(tr("Disconnected"))
            self.log_dialog.append(tr("Disconnected by user"))

    # ------------------------------------------------------------ signály
    def event(self, ev):
        # akce nemají status tip – přejetí přes menu by jinak stavový řádek natrvalo vymazalo
        if ev.type() == QEvent.Type.StatusTip and not ev.tip():
            return True
        return super().event(ev)

    def _remember_status(self, text: str) -> None:
        if text:
            self._status_text = text

    def _on_status(self, gen, text):
        if gen == self.gen:
            self.statusBar().showMessage(text)

    def _on_device(self, gen, text):
        if gen == self.gen:
            self._device_text = text
            self.lbl_device.setText(tr("Device: {text}", text=text))
            self.setWindowTitle(f"AirViewer – {text}")

    def _on_range(self, gen, lo, hi):
        if gen != self.gen:
            return
        rng = range_to_mhz(lo, hi)
        if self._range_hz != (lo, hi):
            self._range_hz = (lo, hi)
            if self.recorder:
                self._rec_write(format_range(lo, hi))
        if self.range_mhz == rng:
            return
        if self.range_mhz is not None:
            self.reset_data()
        self.range_mhz = rng
        self.log_dialog.append(tr("Scan range: {lo} – {hi} MHz", lo=fmt_num(rng[0], 1), hi=fmt_num(rng[1], 1)))
        for pw in self.plots.values():
            pw.getPlotItem().getViewBox().setLimits(xMin=rng[0], xMax=rng[1], minXRange=1.0)
        self._set_x_range(*rng)
        self._set_range_fields(*rng)

    def _on_config(self, gen, cfg):
        if gen != self.gen:
            return
        self.devcfg = cfg
        self.model.nodata = cfg.get("nodata", NODATA)
        if self.recorder and cfg.get("raw"):
            self._rec_write(f"CONFIGURATION: {cfg['raw']}")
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
            add(tr("Full device range ({lo}–{hi} MHz)", lo=f"{cfg['min_mhz']:.0f}", hi=f"{cfg['max_mhz']:.0f}"),
                cfg["min_mhz"], cfg["max_mhz"])
            menu.addSeparator()
        bands = cfg.get("bands")
        if bands:
            # název v závorce („5.470-5.725 (U-NII-2C)“); neuzavřená závorka = celý popisek
            names = {b: (m.group(1) if (m := re.search(r"\((.*)\)", b[2])) else b[2].strip()) for b in bands}
            named = [b for b in bands if "(" in b[2]]
            plain = sorted((b for b in bands if "(" not in b[2]), key=lambda b: b[0])
            for band in sorted(named, key=lambda b: b[0]):
                add(f"{band[0]:.0f}–{band[1]:.0f} MHz   {names[band]}", band[0], band[1])
            if named and plain:
                menu.addSeparator()
            for lo, hi, _ in plain:
                add(f"{lo:.0f}–{hi:.0f} MHz", lo, hi)
        else:
            for label, lo, hi in RANGE_PRESETS:
                if lo not in (None, -1):
                    add(tr(label), lo, hi)

    def apply_range(self, lo: float | None = None, hi: float | None = None):
        if lo is None:
            lo, hi = self.sp_from.value(), self.sp_to.value()
        if hi - lo < 1:
            QMessageBox.warning(self, "AirViewer", tr("The end of the range must be greater than the start."))
            return
        src = self.source
        if not src or not src.supports_range:
            return
        self._set_range_fields(lo, hi)
        src.request_range(lo, hi)
        self.statusBar().showMessage(tr("Changing range to {lo}–{hi} MHz…", lo=fmt_num(lo), hi=fmt_num(hi)))
        self.log_dialog.append(tr("Range request {lo}–{hi} MHz", lo=f"{lo:g}", hi=f"{hi:g}"))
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
        if self.recorder:
            self._rec_write(format_frame(_nr if _nr is not None else self.model.count, values), ts)
            self._rec_frames += 1

    def _on_log(self, gen, text):
        if gen == self.gen:
            self.log_dialog.append(text)

    def _on_error(self, gen, text):
        if gen != self.gen:
            return
        self._had_error = True
        self.statusBar().showMessage(tr("Error: {msg}", msg=text.splitlines()[0]))
        self.log_dialog.append(tr("ERROR: {msg}", msg=text))
        # okno s chybou až po návratu do smyčky událostí – ne uprostřed předávání zdroje novému
        # oknu při změně jazyka; ukáže se v okně, které je v tu chvíli hlavní
        MainWindow._errors_pending += 1
        QTimer.singleShot(0, lambda w=self: MainWindow._error_box(text, w))

    @staticmethod
    def _error_box(text: str, fallback: MainWindow) -> None:
        try:
            MainWindow._show_error_box(text, fallback)
        finally:
            MainWindow._errors_pending -= 1
            later = MainWindow._dialog_after_errors
            if not MainWindow._errors_pending and later is not None:
                MainWindow._dialog_after_errors = None
                if later[0] is MainWindow.current:
                    QTimer.singleShot(0, lambda: later[0].open_connect_dialog(*later[1]))

    @staticmethod
    def _show_error_box(text: str, fallback: MainWindow) -> None:
        win = MainWindow.current or fallback
        try:
            if win is None or not win.isVisible():
                return
        except RuntimeError:                       # okno už je zrušené
            return
        box = QMessageBox(QMessageBox.Icon.Critical, tr("AirViewer – error"), text, parent=win)
        btn_log = box.addButton(tr("Show log"), QMessageBox.ButtonRole.ActionRole)
        btn_retry = box.addButton(tr("Connect…"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(tr("Close"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if MainWindow.current is not win:          # mezitím (z jiného dialogu) změna jazyka
            return
        if box.clickedButton() is btn_log:
            win.show_log()
        elif box.clickedButton() is btn_retry:
            later = MainWindow._dialog_after_errors
            if later is not None and later[0] is win:    # rozpracovaný dialog ze změny jazyka
                MainWindow._dialog_after_errors = None
                win.open_connect_dialog(*later[1])
            else:
                win.open_connect_dialog()        # už otevřený dialog (pod chybou) se jen vyzvedne

    def _on_finished(self, gen):
        if gen == self.gen:
            self.stop_recording(quiet=True)
            self.source = None
            self.range_box.setEnabled(False)
            # po chybě a po dokončeném přehrávání zůstane poslední zpráva
            if not self._had_error and not (self.last_conn and self.last_conn[0] == "replay"):
                self.statusBar().showMessage(tr("Disconnected"))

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
        self.ch_strip.set_data([], None)
        self.lbl_best.setText(tr("Quietest channel: –"))
        self.scale_hits.set_range(0, 10)
        self.lbl_frames.setText(tr("Frames: {n}", n=0))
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
        plan_key = (self.range_mhz, None if self._ch_freqs is None
                    else (tuple(self._ch_freqs), tuple(self._ch_nums)))
        if self._plan_range != plan_key:
            self._plan_range = plan_key
            self._plan = (channel_plan(*self.range_mhz)
                          or device_channel_plan(self._ch_freqs, self._ch_nums, *self.range_mhz))
        best = channel_stats(self._plan, x, m)
        self.ch_strip.set_data(self._plan, best)
        self.lbl_best.setText(tr("Quietest channel: {ch} ({mhz} MHz, busy {occ} %)", ch=best.num,
                                 mhz=fmt_num(best.center, 0 if best.center == int(best.center) else 1),
                                 occ=fmt_num(best.occ * 100, 1))
                              if best else tr("Quietest channel: –"))
        self.lbl_frames.setText(tr("Frames: {n}", n=m.count))

    def _update_fps(self):
        ft = self.frame_times
        if len(ft) >= 2 and time.monotonic() - ft[-1] < 5:
            fps = (len(ft) - 1) / max(ft[-1] - ft[0], 1e-6)
        else:
            fps = 0.0
        self.lbl_fps.setText(f"FPS: {fmt_num(fps, 1)}")
        self._update_rec_label()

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
            parts[0] += tr(" (channel {ch})", ch=ch)
        cs = self.ch_strip.entry_at(fx) if self.ch_strip.isVisible() else None
        if cs is not None and cs.occ is not None:
            parts.append(tr("channel {ch} ±10 MHz: busy {occ} %, average {avg} dBm, max {mx} dBm",
                            ch=cs.num, occ=fmt_num(cs.occ * 100, 1), avg=fmt_num(cs.avg, 1), mx=f"{cs.mx:.0f}"))
        m = self.model
        f0, f1 = self.range_mhz
        if m.n and f0 <= fx < f1:
            i = min(int((fx - f0) / (f1 - f0) * m.n), m.n - 1)
            parts.append(tr("current {cur} / average {avg} / max {mx} dBm",
                             cur=f"{m.current[i]:.0f}", avg=fmt_num(m.avg[i], 1), mx=f"{m.maxv[i]:.0f}"))
            if key == "hist" and PMIN <= fy < PMAX:
                hits = int(m.hist[int(fy - PMIN), i])
                parts.append(trn("{lvl} dBm: {n} hits", hits, lvl=f"{fy:.0f}", n=hits))
        if key == "wf":
            parts.append(tr("time {t} min", t=fmt_num(max(fy, 0), 2)))
        elif key == "rt":
            parts.append(tr("cursor {lvl} dBm", lvl=f"{fy:.0f}"))
        self.lbl_hover.setText("   |   ".join(parts))

    def _on_click(self, ev):
        if ev.double():
            self.reset_zoom()

    # ------------------------------------------------------------ ostatní
    # ------------------------------------------------------------ nahrávání
    def _source_name(self) -> str:
        kind, arg = self.last_conn if self.last_conn else ("demo", None)
        if kind == "live":
            name = arg.host
        elif kind == "replay":
            name = os.path.splitext(os.path.basename(arg[0]))[0]
        else:
            name = "demo"
        return re.sub(r"[^0-9A-Za-z.-]", "_", name)

    def _record_folder(self) -> str:
        return QSettings("AirViewer", "AirViewer").value("record_dir", default_record_dir()) or default_record_dir()

    def toggle_recording(self):
        if self.recorder:
            self.stop_recording()
        else:
            self.start_recording()

    def start_recording(self, folder: str | None = None) -> bool:
        """Začne zapisovat příchozí snímky do nového souboru .dat ve složce nahrávek."""
        if self.recorder:
            return True
        if not self.source:
            QMessageBox.information(self, "AirViewer", tr("Connect to a device (or start the demo) first – "
                                                          "recording saves the incoming data."))
            return False
        folder = folder or self._record_folder()
        path = os.path.join(folder, f"airview-{self._source_name()}-{_dt.datetime.now():%Y%m%d-%H%M%S}.dat")
        try:
            os.makedirs(folder, exist_ok=True)
            self.recorder = Recorder(path)
        except OSError as exc:
            self.recorder = None
            QMessageBox.warning(self, "AirViewer", tr("Cannot create a file in folder {folder}: {exc}",
                                                      folder=folder, exc=exc))
            return False
        self._rec_frames = 0
        self._rec_t0 = time.monotonic()
        if self.devcfg.get("raw"):
            self._rec_write(f"CONFIGURATION: {self.devcfg['raw']}")
        if self._range_hz:
            self._rec_write(format_range(*self._range_hz))
        if self.recorder is None:                  # zápis hlavičky selhal (plný disk…) – zpráva už je
            return False
        self.log_dialog.append(tr("Recording data to {path}", path=path))
        self.statusBar().showMessage(tr("Recording data to {path}", path=path))
        self._update_rec_label()
        return True

    def stop_recording(self, quiet: bool = False) -> None:
        """Ukončí nahrávání. `quiet`: zpráva jen do logu – ve stavovém řádku zůstane chyba
        nebo „Přehrávání dokončeno“ (zdroj skončil sám)."""
        rec, self.recorder = self.recorder, None
        if rec is None:
            return
        try:
            rec.close()
        except OSError:
            pass
        msg = trn("Recording saved: {path} ({n} frames)", self._rec_frames, path=rec.path,
                  n=fmt_num(self._rec_frames))
        if self._rec_frames == 0 and rec.new:
            # bez jediného snímku nejde přehrát (třeba spojení, které se nepovedlo) – nenechávat
            try:
                os.remove(rec.path)
                msg = tr("Recording discarded – no frames were received ({path})", path=rec.path)
            except OSError:
                pass
        self.log_dialog.append(msg)
        if not quiet:
            self.statusBar().showMessage(msg)
        self._update_rec_label()

    def _rec_write(self, line: str, ts: float | None = None) -> None:
        rec = self.recorder
        if rec is None:
            return
        try:
            rec.write(line, ts)
        except OSError as exc:
            path = rec.path
            self.recorder = None
            try:
                rec.close()
            except OSError:
                pass
            if self._rec_frames == 0 and rec.new:  # bez snímku nejde přehrát – nenechávat
                try:
                    os.remove(path)
                except OSError:
                    pass
            self._update_rec_label()
            msg = tr("Recording stopped – writing to {path} failed: {exc}", path=path, exc=exc)
            self.log_dialog.append(msg)
            self.statusBar().showMessage(msg)

    def _update_rec_label(self) -> None:
        on = self.recorder is not None
        self.btn_rec.setText(tr("■ Stop") if on else tr("● Record"))
        self.act_rec.setText(tr("S&top recording") if on else tr("S&tart recording"))
        if on == self.lbl_rec.isHidden():
            if on:       # místo pro ukazatel vezme popiskům – minimální šířka okna se nezvětší
                freed = sum(min(lbl.sizeHint().width(), lbl._min_width)
                            for lbl in (self.lbl_device, self.lbl_best)) - max(self._bar.spacing(), 0)
                self.lbl_rec.set_min_width(max(0, freed))
            for lbl in (self.lbl_device, self.lbl_best):
                lbl.set_min_width(0 if on else self._bar_label_min)
            self.lbl_rec.setVisible(on)
        if on:
            secs = int(time.monotonic() - self._rec_t0)
            h, rest = divmod(secs, 3600)
            t = f"{h}:{rest // 60:02d}:{rest % 60:02d}" if h else f"{rest // 60}:{rest % 60:02d}"
            self.lbl_rec.setText(trn("● REC {t} · {n} frames", self._rec_frames, t=t, n=fmt_num(self._rec_frames)))
            self.lbl_rec.set_short(f"● REC {t}", f"● {t}")
            self.lbl_rec.set_tip(self.recorder.path)

    def save_collected_dialog(self):
        m = self.model
        if m.n == 0 or self.range_mhz is None:
            QMessageBox.information(self, "AirViewer", tr("No data collected yet."))
            return
        # snímky, rozsah a konfiguraci vzít teď – během dialogu se model dál plní (i jiným rozsahem)
        rows, ts = m.waterfall()
        rows, ts = rows.copy(), ts.copy()
        rng_hz = self._range_hz or (self.range_mhz[0] * 1e6, self.range_mhz[1] * 1e6)
        config_raw = self.devcfg.get("raw")
        name = f"airview-{self._source_name()}-{_dt.datetime.now():%Y%m%d-%H%M%S}.dat"
        path, _ = QFileDialog.getSaveFileName(self, tr("Save collected data as recording"),
                                              os.path.join(self._record_folder(), name),
                                              tr("airView recordings (*.dat)"))
        if not path:
            return
        busy = [p for p in (self.recorder.path if self.recorder else None,
                            self.source.path if isinstance(self.source, ReplaySource) else None) if p]
        if any(_same_file(path, p) for p in busy):
            # přepsáním by se nahrávka zkrátila na posledních 3000 snímků (zápis pokračuje dál)
            QMessageBox.warning(self, "AirViewer", tr("{path} is being recorded or played right now – "
                                                      "choose another file name.", path=path))
            return
        try:
            n = save_frames(path, rows, ts, config_raw, rng_hz)
        except OSError as exc:
            QMessageBox.warning(self, "AirViewer", tr("The recording could not be saved: {exc}", exc=exc))
            return
        span = float(ts[-1] - ts[0]) if len(ts) > 1 else 0.0
        msg = trn("Saved {n} frames ({t}) to {path}", n, n=fmt_num(n), t=fmt_duration(span), path=path)
        self.log_dialog.append(msg)
        self.statusBar().showMessage(msg)

    def show_finder(self):
        if self.finder_dialog is None:
            self.finder_dialog = FinderDialog(self)
        self.finder_dialog.show()                  # při zobrazení se sám přepočítá
        self.finder_dialog.raise_()
        self.finder_dialog.activateWindow()

    def set_highlight(self, span: tuple[float, float] | None) -> None:
        """Zvýrazní pásmo (od, do MHz) ve všech třech grafech; None = zrušit."""
        if span is None:
            for item in self._highlights:
                item.hide()
            return
        if not self._highlights:
            for pw in self.plots.values():
                item = pg.LinearRegionItem(movable=False, brush=pg.mkBrush(COL_HIGHLIGHT),
                                           pen=pg.mkPen(255, 255, 255, 160))
                item.setZValue(8)
                pw.addItem(item, ignoreBounds=True)
                self._highlights.append(item)
        for item in self._highlights:
            item.setRegion(span)
            item.show()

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
        path, _ = QFileDialog.getSaveFileName(self, tr("Save image"), name, "PNG (*.png)")
        if path and not self.save_png(path):
            QMessageBox.warning(self, "AirViewer", tr("The image could not be saved."))

    def _help(self):
        QMessageBox.information(self, tr("Controls"), tr(
            "Mouse wheel – zoom the frequency axis (all charts at once)\n"
            "Drag – pan along the frequency axis\n"
            "Double-click / Ctrl+0 – show the full range\n"
            "Click the Real-time View legend – hide/show a trace\n"
            "Ctrl+N / F5 / Ctrl+D – connect / reconnect with the same settings / disconnect\n"
            "Ctrl+R – clear collected data\n"
            "Ctrl+S – save image (PNG)\n"
            "Ctrl+O – play back a recording\n"
            "F9 – start / stop recording\n"
            "Ctrl+Shift+S – save collected data as a recording\n"
            "Ctrl+B – best frequency finder\n"
            "Ctrl+L – device communication log"))

    def _about(self):
        show_about(self)

    def _save_window_state(self):
        st = QSettings("AirViewer", "AirViewer")
        st.setValue("geometry", self.saveGeometry())
        st.setValue("splitter", self.splitter.saveState())

    def closeEvent(self, ev):
        src = self.source
        if src is not None:
            self.hide()                            # čekání na vlákno (níž) už není vidět
        self.stop_source()
        if src is not None:
            src.join(1.5)                          # ať ladicí log stihne doběhnout a zavřít se
        self._save_window_state()
        self.log_dialog.hide()
        if self.finder_dialog is not None:
            self.finder_dialog.close()
        super().closeEvent(ev)


# --------------------------------------------------------------------------- #
class _ErrorRelay(QObject):
    """Neočekávaná výjimka (slot v GUI, jiné vlákno) → log komunikace, ladicí log a jednou
    za běh upozornění. Ve windowed exe není stderr, takže by jinak beze stopy zmizela."""
    raised = Signal(str)

    def __init__(self):
        super().__init__()
        self._seen: set[tuple] = set()
        self._warned = False
        self.raised.connect(self._show, Qt.ConnectionType.QueuedConnection)

    def hook(self, exc_type, exc, tb) -> None:          # sys.excepthook – z libovolného vlákna
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        if sys.stderr is not None:
            try:
                sys.stderr.write(text)
            except (OSError, ValueError):
                pass
        try:
            self.raised.emit(text)
        except RuntimeError:                               # aplikace už končí
            pass

    def thread_hook(self, args) -> None:                   # threading.excepthook
        if args.exc_type is not SystemExit:
            self.hook(args.exc_type, args.exc_value, args.exc_traceback)

    def _show(self, text: str) -> None:
        win = MainWindow.current
        try:
            if win is None or not win.isVisible():
                return
            dbg = getattr(win.source, "dbg", None)
            key = (text, getattr(dbg, "path", None))       # do každého ladicího logu (souboru) jednou
            if key in self._seen:                          # stejná chyba (třeba při každém překreslení)
                return
            self._seen.add(key)
            win.log_dialog.append(tr("INTERNAL ERROR – please report it together with this log:\n{text}",
                                     text=text.rstrip()))
            if dbg is not None:
                dbg.write("ERROR", text.rstrip())
            if self._warned:
                return
            self._warned = True
            box = QMessageBox(QMessageBox.Icon.Warning, "AirViewer", tr(
                "An internal error occurred. AirViewer keeps running, but part of the window may not "
                "have been updated.\nDetails are in the communication log (View → Communication log)."),
                parent=win)
            btn_log = box.addButton(tr("Show log"), QMessageBox.ButtonRole.ActionRole)
            box.addButton(tr("Close"), QMessageBox.ButtonRole.RejectRole)
            box.setWindowModality(Qt.WindowModality.NonModal)
            box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            btn_log.clicked.connect(win.show_log)
            box.show()
        except Exception:                                  # noqa: BLE001 – hlášení chyby nesmí samo spadnout
            pass


_RELAY: _ErrorRelay | None = None


class _ArgParser(argparse.ArgumentParser):
    """Výpis --help a chyb v parametrech ukáže v okně, když exe nemá konzoli (windowed build
    spuštěný z Průzkumníka, přetažením souboru, „Otevřít v programu“) – jinak by tiše skončil."""
    _shown = ""

    def _print_message(self, message, file=None):
        if not message:
            return
        if file is None:
            file = sys.stderr
        if file is None:
            self._shown += message
        else:
            file.write(message)

    def _html(self) -> str:
        """Nápověda / použití ve sloupcích (<pre>), řádek s chybou se smí zalomit (bývá v něm cesta)."""
        text = self._shown.rstrip()
        head, sep, err = text.rpartition("\n" + self.prog + ": error: ")
        if not sep:
            return "<pre>" + html.escape(text) + "</pre>"
        return "<pre>" + html.escape(head) + "</pre><p>" + html.escape(sep.strip() + " " + err) + "</p>"

    def exit(self, status=0, message=None):
        if message:
            self._print_message(message, sys.stderr)
        if self._shown:
            if QApplication.instance() is None:        # okno se zprávou potřebuje aplikaci Qt
                self._app = QApplication(sys.argv[:1])
            box = QMessageBox(QMessageBox.Icon.Information if status == 0 else QMessageBox.Icon.Warning,
                              "AirViewer", self._html())
            box.exec()
        sys.exit(status)


def _range_arg(text: str) -> tuple[float, float]:
    try:
        lo, hi = (float(x) for x in text.split("-"))
    except ValueError:
        lo = hi = 0.0
    if not (0 < lo < hi < 1e5):
        raise argparse.ArgumentTypeError(tr("expected FROM-TO in MHz, e.g. 5150-5875"))
    return lo, hi


def parse_args(argv):
    ap = _ArgParser(prog="AirViewer", description=tr("UBNT airView spectrum analyzer"))
    ap.add_argument("file", nargs="?", metavar=tr("FILE"),
                    help=tr("recording to play back (the same as --replay; also when a .dat file is "
                            "dropped onto AirViewer.exe)"))
    ap.add_argument("--demo", action="store_true", help=tr("run with simulated data"))
    ap.add_argument("--replay", metavar=tr("FILE"), help=tr("play back a recording"))
    ap.add_argument("--speed", type=float, default=10.0, help=tr("playback speed (0 = max)"))
    ap.add_argument("--host", help=tr("connect directly to the device"))
    ap.add_argument("--user", default="ubnt")
    ap.add_argument("--password", default="ubnt")
    ap.add_argument("--scheme", default="auto", choices=["auto", "https", "http"])
    ap.add_argument("--web-port", type=int, default=0)
    ap.add_argument("--airview-port", type=int, default=18888)
    ap.add_argument("--range", metavar=tr("FROM-TO"), type=_range_arg, help=tr("range in MHz, e.g. 5150-5875"))
    ap.add_argument("--record", metavar=tr("FOLDER"), default="", help=tr("record data to folder"))
    ap.add_argument("--no-debug-log", action="store_true", help=tr("do not save the debug log"))
    ap.add_argument("--lang", choices=list(i18n.LANGUAGES), help=tr("user interface language"))
    ap.add_argument("--screenshot", metavar="PNG", help=argparse.SUPPRESS)
    ap.add_argument("--quit-after", type=float, default=0, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.file and (args.replay or args.demo):
        ap.error(tr("FILE cannot be combined with --replay or --demo"))
    return args


def main(argv=None) -> int:
    i18n.set_language(QSettings("AirViewer", "AirViewer").value("language", i18n.DEFAULT_LANGUAGE))
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.lang:
        i18n.set_language(args.lang)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("AirViewer")
    app.setWindowIcon(make_icon())
    global _RELAY
    relay = _RELAY = _ErrorRelay()
    sys.excepthook = relay.hook
    threading.excepthook = relay.thread_hook
    win = MainWindow.current = MainWindow()
    win.show()

    replay = args.replay or args.file
    if args.demo:
        win.start("demo", None)
    elif replay:
        win.start("replay", (replay, args.speed))
    elif args.host:
        win.start("live", LiveConfig(host=args.host, username=args.user, password=args.password,
                                     scheme=args.scheme, web_port=args.web_port,
                                     airview_port=args.airview_port, range_mhz=args.range,
                                     record_path=args.record,
                                     debug_path="" if args.no_debug_log else default_log_dir()))
    elif not win.open_connect_dialog(startup=True):
        return 0
    del win                                # při změně jazyka se okno nahradí

    if args.quit_after:
        def finish():
            win = MainWindow.current
            if args.screenshot:
                win.save_png(args.screenshot)
            win.close()
            app.quit()
        QTimer.singleShot(int(args.quit_after * 1000), finish)
    return app.exec()
