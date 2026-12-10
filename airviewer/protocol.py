"""
Komunikace se zařízením Ubiquiti airMAX (airOS 5.x / 6.x) v režimu airView.

 1. HTTP(S) přihlášení přes /login.cgi (session cookie AIROS_*)
 2. POST /airview.cgi  start=1   -> zařízení přepne rádio do spektrální analýzy
 3. TCP spojení na port 18888, textový protokol, řádky ukončené "\\n":

      CONNECT: \\n          -> CONFIGURATION: verze,firmware,datum,id,model,jméno,MAC,...,
                               <od|do|název~...>,<rozlišení Hz>,<kanál|frekvence|šířka~...>,
                               ,1,dbm,<popis>,1,<hodnota bez dat>,<min MHz>,<max MHz>
      REQUEST RANGE: <od_Hz>,<do_Hz>\\n   -> SCAN RANGE: <od_Hz>,<do_Hz>
      START SCAN: \\n                     -> RESULT: 0
      STOP SCAN: \\n                      -> RESULT: 0
      GET FRAME: <číslo>\\n               -> FRAME: <číslo>,<dBm>,<dBm>,...

    Hned po START SCAN zařízení vrací snímek 0 se samými -150 (ještě nemá data)
    a první skutečný snímek může trvat i desítky sekund (ladí rádio přes celé pásmo).

    Chování originálního klienta (airview.jar z firmwaru, com.ubnt.device.remote.tcp.
    TCPConnection_v2) – AirViewer ho napodobuje:
      * GET FRAME nese číslo: první dotaz Long.MIN_VALUE, pak číslo snímku + 1, pak číslo
        posledního přijatého snímku; snímek se stejným číslem je duplicita,
      * dotazy v pevném rytmu, interval adaptivně od 100 ms (viz PollPacer), na odpověď čeká
        max. 2 s, pak se ptá znovu; „FRAME: <číslo>,“ bez hodnot = nic nového,
      * změna rozsahu: STOP SCAN, REQUEST RANGE, START SCAN.
    Server (spectralserver, spouští ho /sbin/airview) má hlídače nečinnosti: když klient
    přestane posílat požadavky / odpojí se, skončí, zařízení provede soft restart a vrátí se
    do původního režimu (AP/stanice). airview.cgi start=1 ho spustí jen, když neběží.

Formát nahrávky (kompatibilní s py-ubnt-airviewer):  <unix_ts>\\x01<řádek>\\n
"""
from __future__ import annotations

import http.cookiejar
import json
import math
import os
import re
import socket
import ssl
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
import dataclasses
from dataclasses import dataclass

import numpy as np

from .i18n import fmt_num, tr, trn


class AirViewError(Exception):
    """Chyba se srozumitelnou zprávou pro uživatele."""


class AuthError(AirViewError):
    """Špatné jméno nebo heslo – nemá smysl to zkoušet znovu."""


# --------------------------------------------------------------------------- #
#  Frekvenční rozsahy
# --------------------------------------------------------------------------- #
# (popis – překládá se až při zobrazení, od MHz, do MHz);  None = celý rozsah zařízení, -1 = vlastní
RANGE_PRESETS = [
    ("Full device range", None, None),
    ("5 GHz – 5150–5875 MHz", 5150, 5875),
    ("5 GHz – U-NII-1 (5150–5250 MHz)", 5150, 5250),
    ("5 GHz – U-NII-2 (5250–5350 MHz)", 5250, 5350),
    ("5 GHz – U-NII-2e (5470–5725 MHz)", 5470, 5725),
    ("5 GHz – U-NII-3 (5725–5875 MHz)", 5725, 5875),
    ("2.4 GHz (2402–2497 MHz)", 2402, 2497),
    ("Custom (from – to)", -1, -1),
]

# Když zařízení nepošle CONFIGURATION: nejdřív široký rozsah, pak užší.
BAND_RANGES = {
    "5": [(4900, 6100), (5150, 5875), (5470, 5725)],
    "2": [(2300, 2500), (2402, 2497)],
    "3": [(3300, 3800), (3400, 3700)],
    "9": [(902, 928)],
}

NODATA = -150.0
FIRST_FRAME_SEQ = -(2 ** 63)      # první „GET FRAME: <n>“ originálního klienta (Java Long.MIN_VALUE)


def guess_band(info: dict) -> str:
    freq = info.get("freq_mhz") or 0
    if freq >= 4800:
        return "5"
    if freq >= 3000:
        return "3"
    if freq >= 2000:
        return "2"
    if freq >= 800:
        return "9"
    model = (info.get("model") or "").upper()
    for key, band in (("M900", "9"), ("M365", "3"), ("M3", "3"), ("M2", "2"), ("M5", "5")):
        if key in model:
            return band
    return "5"


# --------------------------------------------------------------------------- #
#  Parsování odpovědí
# --------------------------------------------------------------------------- #
def split_reply(line: str) -> tuple[str, str]:
    if ":" in line:
        key, val = line.split(":", 1)
        return key.strip().upper(), val.strip()
    return line.strip().upper(), ""


def parse_frame(val: str):
    parts = [p for p in val.replace(" ", "").split(",") if p]
    if len(parts) < 2:
        return None
    try:
        nr = int(parts[0])
        vals = np.array([float(p) for p in parts[1:]], dtype=np.float32)
    except ValueError:
        return None
    return nr, vals


def frame_number(val: str) -> int | None:
    """Číslo snímku z odpovědi FRAME – i z prázdné „FRAME: 18,“ (nic nového)."""
    head = val.split(",", 1)[0].strip()
    try:
        return int(head)
    except ValueError:
        return None


def parse_range(val: str):
    try:
        lo, hi = (float(x) for x in val.replace(" ", "").split(",")[:2])
    except ValueError:
        return None
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
        return None
    return lo, hi


def _num(text: str):
    """Číslo v rozumných mezích, jinak None (inf/nan ani nesmyslně velké hodnoty od zařízení se
    nepoužijí – frekvence v Hz jsou nejvýš ~1e10, v MHz se násobí 1e6)."""
    try:
        x = float(text)
    except ValueError:
        return None
    return x if math.isfinite(x) and abs(x) < 1e12 else None


def _join_lists(fields: list[str]) -> list[str]:
    """Spojí zpět seznam (od|do|název~…), který rozdělila čárka v názvu pásma.

    Pokračování je pole, jehož první položka (před „~“) nemá „|“ – buď obsahuje další položky
    seznamu, nebo předchozí název má neuzavřenou závorku a pole není číslo (rozlišení)."""
    out: list[str] = []
    for fld in fields:
        if out and "|" in out[-1]:
            prev_label = out[-1].rsplit("~", 1)[-1].rsplit("|", 1)[-1]
            first = fld.split("~", 1)[0]
            unclosed = prev_label.count("(") > prev_label.count(")") and bool(fld.strip()) and _num(fld) is None
            if "|" not in first and ("|" in fld or unclosed):
                out[-1] += "," + fld
                continue
        out.append(fld)
    return out


def parse_configuration(val: str) -> dict:
    """Rozebere odpověď CONFIGURATION na CONNECT (viz docstring modulu)."""
    fields = [f.strip() for f in val.split(",")]
    cfg: dict = {"raw": val}                          # celý řádek – pro uložení do nahrávky
    if len(fields) > 6:
        cfg["firmware"] = fields[1]
        cfg["model"] = fields[4] or fields[5]
        cfg["mac"] = fields[6].replace(":", "").upper()
    lists = [f.strip() for f in _join_lists(val.split(","))]
    for i, fld in enumerate(lists):
        if "|" not in fld:
            continue
        items = [p.split("|") for p in fld.split("~") if p]
        if not items or any(len(p) != 3 for p in items):
            continue
        firsts = [_num(p[0]) for p in items]
        seconds = [_num(p[1]) for p in items]
        if any(x is None for x in firsts + seconds):
            continue
        if all(x > 1e7 for x in firsts):              # pásma: od_Hz|do_Hz|název
            cfg["bands"] = [(a / 1e6, b / 1e6, p[2]) for a, b, p in zip(firsts, seconds, items)]
            res = _num(lists[i + 1]) if i + 1 < len(lists) else None
            if res and 1e3 <= res <= 1e8:
                cfg["resolution_mhz"] = res / 1e6
        else:                                          # kanály: číslo|frekvence_Hz|šířka_Hz
            try:
                cfg["channels"] = [(int(p[0]), b / 1e6) for b, p in zip(seconds, items)]
            except ValueError:
                pass
    tail = [_num(f) for f in fields[-3:]]
    if len(tail) == 3 and all(x is not None for x in tail) and tail[0] < 0 < tail[1] < tail[2]:
        cfg["nodata"], cfg["min_mhz"], cfg["max_mhz"] = tail
    return cfg


_ERROR_RE = re.compile(r"err|invalid|unknown|fail|denied|unsupported|not allowed", re.I)


def is_error_reply(line: str) -> bool:
    return bool(_ERROR_RE.search(line))


def _short(line: str, limit: int = 300) -> str:
    return line if len(line) <= limit else tr("{line}… ({n} chars)", line=line[:limit], n=len(line))


# --------------------------------------------------------------------------- #
#  HTTP(S) – přihlášení a zapnutí airView
# --------------------------------------------------------------------------- #
def legacy_ssl_context() -> ssl.SSLContext:
    """Starší airOS mají self-signed certifikát, TLS 1.0 a slabé šifry."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        ctx.minimum_version = ssl.TLSVersion.TLSv1
    except (ValueError, AttributeError):
        pass
    try:
        ctx.set_ciphers("ALL:@SECLEVEL=0")
    except ssl.SSLError:
        pass
    ctx.options |= getattr(ssl, "OP_LEGACY_SERVER_CONNECT", 0x4)
    return ctx


def _multipart(fields: dict) -> tuple[bytes, str]:
    boundary = "----AirViewer" + uuid.uuid4().hex
    out = []
    for key, value in fields.items():
        out.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n')
    out.append(f"--{boundary}--\r\n")
    return "".join(out).encode("utf-8"), f"multipart/form-data; boundary={boundary}"


class WebSession:
    def __init__(self, host: str, scheme: str, port: int = 0, timeout: float = 10.0, trace=None):
        self.scheme = scheme
        self.base = f"{scheme}://{host}" + (f":{port}" if port else "")
        self.timeout = timeout
        self.trace = trace            # trace(text) – ladicí log (bez těla požadavku = bez hesla)
        self.cookies = http.cookiejar.CookieJar()
        # vždy přímo, bez proxy (HTTP(S)_PROXY, proxy z nastavení Windows): zařízení je v místní
        # síti a airView port se stejně připojuje napřímo – přes proxy by přihlášení selhalo
        # s matoucí chybou, nebo by „prošlo“ na stránce proxy a zařízení by se nepřepnulo
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(self.cookies),
            urllib.request.HTTPSHandler(context=legacy_ssl_context()),
        )
        self.opener.addheaders = [("User-Agent", "Mozilla/5.0 (AirViewer)")]

    def request(self, path: str, data: bytes | None = None, content_type: str | None = None):
        req = urllib.request.Request(self.base + path, data=data)
        if content_type:
            req.add_header("Content-Type", content_type)
        method = "POST" if data is not None else "GET"
        t0 = time.monotonic()
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                body = resp.read().decode("utf-8", "replace")
                status, url = resp.status, resp.geturl()
        except Exception as exc:
            if self.trace:
                self.trace(f"{method} {self.base + path} -> CHYBA po {time.monotonic() - t0:.1f} s: {exc!r}")
            raise
        if self.trace:
            self.trace(f"{method} {self.base + path} -> HTTP {status} {url} ({len(body)} B, "
                       f"{time.monotonic() - t0:.1f} s): {_short(' '.join(body.split()), 2000)}")
        return status, url, body

    def login(self, username: str, password: str) -> None:
        self.request("/login.cgi")  # session cookie
        fields = {"uri": "/index.cgi", "username": username, "password": password}
        attempts = (
            (urllib.parse.urlencode(fields).encode(), "application/x-www-form-urlencoded"),
            _multipart(fields),
        )
        for body, ctype in attempts:
            _, url, text = self.request("/login.cgi", body, ctype)
            low = text.lower()
            if "invalid credentials" in low:
                raise AuthError(tr("Invalid user name or password."))
            on_login_page = "login.cgi" in url and ('type="password"' in low or "name=\"password\"" in low)
            if not on_login_page:
                return
        raise AirViewError(tr("Login failed – the device keeps returning the login page."))

    def device_info(self) -> dict:
        info: dict = {}
        try:
            _, _, text = self.request("/status.cgi")
            data, _ = json.JSONDecoder().raw_decode(text, text.index("{"))
        except Exception:
            return info
        host = data.get("host") or {}
        info["model"] = (host.get("devmodel") or "").strip()
        info["hostname"] = (host.get("hostname") or "").strip()
        info["firmware"] = host.get("fwversion") or ""
        ifaces = data.get("interfaces") or []
        mac = ""
        for name in ("wifi0", "ath0", "eth0"):
            mac = next((i.get("hwaddr") for i in ifaces if i.get("ifname") == name and i.get("hwaddr")), "")
            if mac:
                break
        if not mac:
            mac = next((i["hwaddr"] for i in ifaces if i.get("hwaddr", "00:00:00:00:00:00") != "00:00:00:00:00:00"), "")
        info["mac"] = mac.replace(":", "").upper()
        m = re.search(r"\d{3,5}", str((data.get("wireless") or {}).get("frequency", "")))
        if m:
            info["freq_mhz"] = int(m.group())
        return info

    def start_airview(self) -> None:
        try:
            self.request("/airview.cgi", b"start=1", "application/x-www-form-urlencoded")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise AirViewError(tr("The device does not support airView (/airview.cgi not found).")) from exc
            self.request("/airview.cgi?start=1")


# --------------------------------------------------------------------------- #
#  TCP – řádkový protokol
# --------------------------------------------------------------------------- #
class LineSocket:
    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.buf = b""

    def send(self, line: str) -> None:
        self.sock.settimeout(10.0)      # poll_line(0) mohl nechat socket neblokující
        self.sock.sendall(line.encode("ascii"))

    def readline(self, timeout: float, on_wait=None) -> str:
        """Přečte řádek. `on_wait(sekund)` se volá zhruba každé 2 s čekání."""
        start = time.monotonic()
        deadline = start + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AirViewError(tr("The device did not respond within {t:.0f} s.", t=timeout))
            line = self.poll_line(min(remaining, 2.0))
            if line is not None:
                return line
            if on_wait:
                on_wait(time.monotonic() - start)

    def poll_line(self, timeout: float) -> str | None:
        """Řádek, pokud dorazí do `timeout` s, jinak None (rozpracovaný řádek zůstane v bufferu).
        timeout=0 jen vybere, co už leží v bufferu/socketu."""
        deadline = time.monotonic() + timeout
        while b"\n" not in self.buf:
            remaining = max(0.0, deadline - time.monotonic())
            self.sock.settimeout(remaining if remaining > 0 else 0.0)
            try:
                chunk = self.sock.recv(65536)
            except (socket.timeout, BlockingIOError):
                return None
            if not chunk:
                raise AirViewError(tr("The device closed the connection."))
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        return line.decode("ascii", "replace").strip()

    def close(self) -> None:
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


class DebugLog:
    """Ladicí log relace: vše odeslané/přijaté (časy v ms), HTTP kroky, stavy a chyby.

    Opakovaný identický FRAME se zapíše jen zkráceně. Nad MAX_FULL bajtů se snímky
    zapisují jen jako souhrn, aby log nezaplnil disk.
    """
    MAX_FULL = 200 * 1024 * 1024

    def __init__(self, path: str, on_error=None):
        self.path = path
        self.fh = open(path, "a", encoding="utf-8", errors="replace", newline="\n")
        self.size = 0
        self._last_frame = None
        self._repeats = 0
        self._lock = threading.Lock()
        self.on_error = on_error         # on_error(exc) jednou, když zápis selže (plný disk…)
        self.failed: OSError | None = None

    def write(self, kind: str, text: str) -> None:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S") + f".{int(time.time() * 1000) % 1000:03d}"
        line = f"{stamp} {kind:<6} {text}\n"
        failed = None
        with self._lock:
            if self.failed is not None or self.fh.closed:
                return
            try:
                self.fh.write(line)
                self.fh.flush()
                self.size += len(line)
            except OSError as exc:       # plný disk ap.: log se vypne, relace běží dál
                failed = self.failed = exc
                self._discard()
        if failed is not None and self.on_error is not None:
            self.on_error(failed)

    def _discard(self) -> None:
        try:
            self.fh.close()              # zavře soubor, i když dopsání bufferu selže
        except OSError:
            pass

    def recv(self, line: str) -> None:
        if line.startswith("FRAME"):
            if line == self._last_frame:
                self._repeats += 1
                self.write("<", tr("FRAME identical to the previous one (repeat {n}, {chars} chars)",
                                     n=self._repeats, chars=len(line)))
                return
            self._last_frame, self._repeats = line, 0
            if self.size > self.MAX_FULL:
                nr = line.split(":", 1)[1].split(",", 1)[0].strip()
                self.write("<", tr("FRAME {nr} ({n} values, log is already large – abbreviated)",
                                         nr=nr, n=line.count(",")))
                return
        self.write("<", line)

    def close(self) -> None:
        with self._lock:
            self._discard()


class _TeeSink:
    """Přeposílá vše do GUI a zároveň zapisuje do ladicího logu."""

    def __init__(self, inner, dbg: DebugLog):
        self.inner, self.dbg = inner, dbg

    def status(self, text): self.dbg.write("STATUS", text); self.inner.status(text)
    def device(self, text): self.dbg.write("DEVICE", text); self.inner.device(text)
    def config(self, cfg): self.dbg.write("CONFIG", repr(cfg)); self.inner.config(cfg)
    def range(self, lo, hi): self.dbg.write("RANGE", f"{lo:.0f},{hi:.0f}"); self.inner.range(lo, hi)
    def frame(self, ts, nr, values): self.inner.frame(ts, nr, values)
    def log(self, text): self.dbg.write("LOG", text); self.inner.log(text)
    def error(self, text): self.dbg.write("ERROR", text); self.inner.error(text)

    def finished(self):
        try:
            self.dbg.write("END", "konec relace")
            self.dbg.close()
        finally:
            self.inner.finished()           # GUI se o konci dozví vždy


class Recorder:
    """Nahrávka ve formátu py-ubnt-airviewer (<unix_ts>\\x01<řádek>); každý řádek hned na disk."""

    def __init__(self, path: str):
        self.path = path
        self.fh = open(path, "a", encoding="ascii", errors="replace", newline="\n")
        self.new = self.fh.tell() == 0     # soubor vznikl teď (prázdný) – nic cizího v něm není

    def write(self, line: str, ts: float | None = None) -> None:
        self.fh.write(f"{time.time() if ts is None else ts}\x01{line}\n")
        self.fh.flush()

    def close(self) -> None:
        self.fh.close()


def format_frame(nr: int, vals: np.ndarray) -> str:
    """Řádek FRAME jako od zařízení (celé dBm bez desetinných míst)."""
    if np.all(vals == np.round(vals)):
        text = ",".join(map(str, vals.astype(np.int32).tolist()))
    else:
        text = ",".join(f"{v:g}" for v in vals.tolist())
    return f"FRAME: {nr},{text}"


def format_range(lo_hz: float, hi_hz: float) -> str:
    return f"SCAN RANGE: {int(round(lo_hz))},{int(round(hi_hz))}"


# --------------------------------------------------------------------------- #
#  Zdroje dat (běží ve vlastním vlákně)
# --------------------------------------------------------------------------- #
class Sink:
    """Rozhraní příjemce dat. Metody se volají z pracovního vlákna."""

    def status(self, text: str): ...
    def device(self, text: str): ...
    def config(self, cfg: dict): ...
    def range(self, lo_hz: float, hi_hz: float): ...
    def frame(self, ts: float, nr: int, values: np.ndarray): ...
    def log(self, text: str): ...
    def error(self, text: str): ...
    def finished(self): ...


class Source(threading.Thread):
    supports_range = False

    def __init__(self, sink: Sink):
        super().__init__(daemon=True)
        self.sink = sink
        self._halt = threading.Event()
        self._lock = threading.Lock()
        self._pending_range: tuple[float, float] | None = None

    @property
    def halted(self) -> bool:
        return self._halt.is_set()

    def stop(self) -> None:
        self._halt.set()
        self.on_stop()

    def request_range(self, lo_mhz: float, hi_mhz: float) -> None:
        """Volá GUI: změnit rozsah skenování za běhu."""
        with self._lock:
            self._pending_range = (float(lo_mhz), float(hi_mhz))

    def _take_pending_range(self):
        with self._lock:
            rng, self._pending_range = self._pending_range, None
        return rng

    def on_stop(self) -> None:
        pass

    def cleanup(self) -> None:
        pass

    def work(self) -> None:
        raise NotImplementedError

    def run(self) -> None:
        try:
            self.work()
        except AirViewError as exc:
            if not self.halted:
                self.sink.error(str(exc))
        except Exception as exc:  # noqa: BLE001 – chyby z vlákna ukážeme uživateli
            if not self.halted:
                self.sink.log(traceback.format_exc())
                self.sink.error(f"{type(exc).__name__}: {exc}")
        finally:
            try:
                self.cleanup()
            finally:
                self.sink.finished()


@dataclass
class LiveConfig:
    host: str
    username: str = "ubnt"
    password: str = "ubnt"
    scheme: str = "auto"          # auto / https / http
    web_port: int = 0             # 0 = výchozí
    airview_port: int = 18888
    range_mhz: tuple[float, float] | None = None   # None = celý rozsah zařízení
    start_timeout: float = 90.0   # zařízení čeká na klienta ~90 s, pak se vrátí do AP
    skip_login: bool = False
    record_path: str = ""
    debug_path: str = ""          # ladicí log (soubor); prázdné = vypnuto
    # Jako originální Java klient (airview.jar, TCPConnection_v2): na odpověď na GET FRAME
    # čeká 2 s a pak se zeptá znovu – server airView nesmí vidět dlouhé ticho, jinak to
    # vyhodnotí jako nečinnost, skončí a zařízení se vrátí do AP.
    reply_timeout: float = 2.0
    stall_timeout: float = 6.0    # tak dlouho bez jediné odpovědi → nové spojení
    first_stall_timeout: float = 45.0   # totéž před prvním snímkem (nové spojení = sken od začátku)
    max_restarts: int = 3         # kolikrát po sobě (bez nových dat) airView automaticky obnovit


class LiveSource(Source):
    supports_range = True

    def __init__(self, sink: Sink, cfg: LiveConfig):
        super().__init__(sink)
        self.cfg = cfg
        self._ui = sink               # přímo do GUI (protokolové řádky jdou do logu zvlášť)
        self.dbg: DebugLog | None = None
        if cfg.debug_path:
            try:
                self.dbg = DebugLog(cfg.debug_path, on_error=self._debug_log_failed)
            except OSError:
                self.dbg = None
        if self.dbg:
            from . import __version__
            self.sink = _TeeSink(sink, self.dbg)
            c = dataclasses.replace(cfg, password="***")
            self.dbg.write("START", tr("AirViewer {version} – debug log, settings: {cfg}", version=__version__, cfg=c))
        self.rec: Recorder | None = None
        self._ls: LineSocket | None = None
        self._info: dict = {}
        self.devcfg: dict = {}
        self._wanted: tuple[float, float] | None = cfg.range_mhz
        self._raw_logged = 0
        self._scan_started = time.monotonic()
        self._restarted = False      # airView znovu spuštěný přes airview.cgi (první průchod bývá delší)

    def _debug_log_failed(self, exc: OSError) -> None:
        # rovnou do GUI – přes _TeeSink by se zápis do logu zkoušel znovu
        self._ui.log(tr("The debug log could not be written ({exc}) – it is switched off for this connection",
                        exc=exc))

    # ---- vlákno ----
    def work(self) -> None:
        cfg = self.cfg
        if cfg.record_path:
            self.rec = Recorder(cfg.record_path)
            self.sink.log(tr("Recording data to {path}", path=cfg.record_path))
        ls = None
        if not cfg.skip_login:
            # airView může na zařízení ještě běžet (čeká na klienta až 90 s) – zkusit rovnou
            ls = self._try_existing()
        if ls is None:
            if not cfg.skip_login:
                session = self._login()
                self._check_halt()
                self._info = session.device_info()
                if self._info:
                    self.sink.log(tr("Device: {text}", text=self._info))
                self.sink.device(self._describe(self._info))
                self.sink.status(tr("Starting airView on the device…"))
                # přihlášení trvá i několik sekund – po Odpojit/F5 už rádio zařízení nepřepínat
                self._check_halt()
                session.start_airview()
                self.sink.log(tr("airview.cgi: start=1 sent – the device is switching the radio and may be "
                                 "completely unreachable for a while"))
                self._halt.wait(2.0)
            else:
                self.sink.device(self._describe(self._info))
            ls = self._handshake_with_retry(restart=None if cfg.skip_login else self._kick_airview)
        self._frame_loop(ls)

    def on_stop(self) -> None:
        with self._lock:
            if self._ls:
                self._ls.close()

    def cleanup(self) -> None:
        with self._lock:
            if self._ls:
                self._ls.close()
                self._ls = None
        if self.rec:
            self.rec.close()

    # ---- pomocné ----
    def _check_halt(self) -> None:
        if self.halted:
            raise AirViewError(tr("Interrupted."))

    def _describe(self, info: dict) -> str:
        name = info.get("model") or info.get("hostname") or self.cfg.host
        if info.get("mac"):
            name += f" ({info['mac']})"
        return tr("{name} at ubnt://{host}:{port}", name=name, host=self.cfg.host, port=self.cfg.airview_port)

    def _login(self) -> WebSession:
        cfg = self.cfg
        schemes = ["https", "http"] if cfg.scheme == "auto" else [cfg.scheme]
        last = ""
        for scheme in schemes:
            if self.halted:
                raise AirViewError(tr("Interrupted."))
            trace = (lambda text: self.dbg.write("HTTP", text)) if self.dbg else None
            session = WebSession(cfg.host, scheme, cfg.web_port, trace=trace)
            self.sink.status(tr("Logging in to {base} …", base=session.base))
            self.sink.log(tr("Login: {base}/login.cgi (user {user})", base=session.base, user=cfg.username))
            try:
                session.login(cfg.username, cfg.password)
                self.sink.log(tr("Login OK"))
                return session
            except AirViewError:
                raise
            except urllib.error.HTTPError as exc:
                last = f"{session.base}: HTTP {exc.code} {exc.reason}"
            except (urllib.error.URLError, OSError) as exc:
                last = f"{session.base}: {getattr(exc, 'reason', exc)}"
            self.sink.log(tr("Error: {msg}", msg=last))
        raise AirViewError(tr("Cannot connect to the device web interface.\n{last}", last=last))

    def _send(self, ls: LineSocket, cmd: str) -> None:
        ls.send(cmd + "\n")
        if self.rec:
            self.rec.write(cmd)
        if self.dbg:
            self.dbg.write(">", cmd)
        if not cmd.startswith("GET FRAME"):
            self._ui.log(f"> {cmd}")

    def _recv(self, ls: LineSocket, timeout: float = 10.0, on_wait=None) -> str:
        try:
            line = ls.readline(timeout, on_wait)
        except AirViewError as exc:
            if self.dbg:
                self.dbg.write("TCP", tr("read failed: {exc}", exc=exc))
            raise
        self._log_rx(line)
        return line

    def _log_rx(self, line: str) -> None:
        if self.rec:
            self.rec.write(line)
        if self.dbg:
            self.dbg.recv(line)
        if not line.startswith("FRAME"):
            self._ui.log(f"< {_short(line)}")
        elif self._raw_logged < 2:
            self._raw_logged += 1
            self._ui.log(f"< {_short(line, 160)}")

    def _connect(self, timeout: float) -> socket.socket:
        cfg = self.cfg
        t0 = time.monotonic()
        try:
            sock = socket.create_connection((cfg.host, cfg.airview_port), timeout=timeout)
        except OSError as exc:
            if self.dbg:
                self.dbg.write("TCP", tr("connection to {host}:{port} failed after {t:.1f} s: {exc!r}",
                                         host=cfg.host, port=cfg.airview_port, t=time.monotonic() - t0, exc=exc))
            raise
        if self.dbg:
            local = sock.getsockname()
            self.dbg.write("TCP", tr("connected to {host}:{port} in {t:.2f} s (local {lhost}:{lport})",
                                     host=cfg.host, port=cfg.airview_port, t=time.monotonic() - t0,
                                     lhost=local[0], lport=local[1]))
        return sock

    def _reply(self, ls: LineSocket, timeout: float = 15.0):
        """Další odpověď, která není FRAME (opožděné snímky přeskočí)."""
        for _ in range(10):
            line = self._recv(ls, timeout)
            key, val = split_reply(line)
            if key != "FRAME":
                break
        return key, val, line

    def _set_range(self, ls: LineSocket, lo: float, hi: float, timeout: float = 15.0):
        self._send(ls, f"REQUEST RANGE: {int(round(lo * 1e6))},{int(round(hi * 1e6))}")
        key, val, line = self._reply(ls, timeout)
        if key == "SCAN RANGE" and parse_range(val):
            return parse_range(val)
        if is_error_reply(line):
            self.sink.log(tr("The device rejected range {lo:g}–{hi:g} MHz", lo=lo, hi=hi))
            return None
        return lo * 1e6, hi * 1e6

    def _start_scan(self, ls: LineSocket, timeout: float = 15.0) -> None:
        self._send(ls, "START SCAN: ")
        key, val, line = self._reply(ls, timeout)
        if is_error_reply(line) or (key == "RESULT" and val not in ("", "0")):
            raise AirViewError(tr("The device refused to start scanning: {line}", line=line))

    def _try_existing(self) -> LineSocket | None:
        cfg = self.cfg
        self.sink.status(tr("Checking whether airView is already running on {host}…", host=cfg.host))
        try:
            sock = self._connect(3)
        except OSError:
            return None
        ls = LineSocket(sock)
        with self._lock:
            self._ls = ls
        if self.halted:                             # stop() přišel během connect() – spojení nezavřel
            with self._lock:
                ls.close()
                self._ls = None
            return None
        try:
            self._handshake(ls)
        except (OSError, AirViewError) as exc:
            if self.halted:
                return None
            self.sink.log(tr("airView port is open, but the connection failed: {exc}", exc=exc))
            with self._lock:
                ls.close()
                self._ls = None
            return None
        self.sink.log(tr("airView was already running on the device – connected directly, "
                          "without switching the radio again"))
        return ls

    def _web_alive(self) -> bool:
        cfg = self.cfg
        port = cfg.web_port or (80 if cfg.scheme == "http" else 443)
        try:
            socket.create_connection((cfg.host, port), timeout=2).close()
            alive = True
            msg = tr("Diagnostics: device web interface (port {port}) responds – only waiting for the airView server",
                     port=port)
        except OSError:
            alive = False
            msg = tr("Diagnostics: device web interface (port {port}) does NOT respond – the whole device is "
                     "temporarily unreachable (switching the radio)", port=port)
        self.sink.log(msg)
        return alive

    def _kick_airview(self) -> None:
        """Znovu airview.cgi start=1 (s novým přihlášením – staré mohlo vypršet).

        Bezpečné opakovat: zařízení airView spustí jen tehdy, když neběží (/sbin/airview
        status). Dokud se po skončení ještě vrací do AP (teardown + soft restart), požadavek
        ignoruje – proto se během čekání posílá opakovaně."""
        self.sink.log(tr("airView server is not accepting connections – sending airview.cgi start=1 again"))
        try:
            session = self._login()
            if self.halted:                         # mezitím Odpojit – rádio už nepřepínat
                return
            session.start_airview()
            self._restarted = True
        except AuthError:
            raise
        except AirViewError as exc:
            self.sink.log(tr("Restarting airView failed: {exc}", exc=exc))
        except (urllib.error.URLError, OSError) as exc:
            self.sink.log(tr("Restarting airView failed: {exc}", exc=getattr(exc, "reason", exc)))

    def _handshake_with_retry(self, timeout: float | None = None, restart=None) -> LineSocket:
        """Připojení + CONNECT/REQUEST RANGE/START SCAN, opakovaně až do `timeout` s.

        `restart()` se zavolá, když airView port spojení odmítá a web zařízení odpovídá
        (airView neběží) – nejdřív po 10 s, pak nejvýš jednou za 20 s."""
        cfg = self.cfg
        t_start = time.monotonic()
        deadline = t_start + (cfg.start_timeout if timeout is None else timeout)
        last_diag = t_start
        last_restart = t_start - 10.0
        self.sink.status(tr("Connecting to airView server {host}:{port} …", host=cfg.host, port=cfg.airview_port))
        while True:
            if self.halted:
                raise AirViewError(tr("Interrupted."))
            ls = None
            try:
                sock = self._connect(4)
                ls = LineSocket(sock)
                with self._lock:
                    self._ls = ls
                self._check_halt()                  # stop() během connect() spojení nezavřel
                self._handshake(ls)
                return ls
            except (OSError, AirViewError) as exc:
                if self.halted:
                    raise AirViewError(tr("Interrupted.")) from exc
                if ls:
                    with self._lock:
                        ls.close()
                        self._ls = None
                now = time.monotonic()
                self.sink.log(tr("airView not responding yet ({t:.0f} s): {exc}", t=now - t_start, exc=exc))
                refused = isinstance(exc, ConnectionRefusedError)
                if (restart and refused and now - last_restart >= 20.0) or now - last_diag >= 12:
                    last_diag = now
                    if self._web_alive() and restart and refused and now - last_restart >= 20.0:
                        last_restart = now
                        restart()
                        now = time.monotonic()
                if now > deadline:
                    raise AirViewError(tr(
                        "airView server {host}:{port} still not responding after {t:.0f} s.\n{exc}\n\n"
                        "The device is often completely unreachable for a while when switching the radio. If the "
                        "device web interface shows \"Wireless Mode: Spectrum Analyzer\", try File → Reconnect (F5) – "
                        "AirViewer will connect directly. Alternatively, increase \"Wait for airView to start\" "
                        "in the advanced settings.",
                        host=cfg.host, port=cfg.airview_port, t=now - t_start, exc=exc,
                    )) from exc
                self.sink.status(tr("Waiting for the device to start airView… {t:.0f} / {total:.0f} s",
                                    t=now - t_start, total=deadline - t_start))
                self._halt.wait(1.0)

    def _handshake(self, ls: LineSocket) -> None:
        self._send(ls, "CONNECT: ")
        key, val, line = self._reply(ls)
        if key == "CONFIGURATION":
            self.devcfg = parse_configuration(val)
            d = self.devcfg
            self.sink.log(tr(
                "Configuration: {model}, firmware {fw}, range {lo}–{hi} MHz, resolution {res:g} kHz, "
                "{bands}, {channels}",
                model=d.get("model", "?"), fw=d.get("firmware", "?"), lo=d.get("min_mhz", "?"),
                hi=d.get("max_mhz", "?"), res=d.get("resolution_mhz", 0) * 1000,
                bands=trn("{n} bands", len(d.get("bands", [])), n=len(d.get("bands", []))),
                channels=trn("{n} channels", len(d.get("channels", [])), n=len(d.get("channels", [])))))
            self.sink.config(self.devcfg)
            if not self._info and d.get("model"):
                self.sink.device(self._describe({"model": d["model"], "mac": d.get("mac", "")}))
        elif is_error_reply(line):
            raise AirViewError(tr("The device refused the connection: {line}", line=line))

        full = (self.devcfg["min_mhz"], self.devcfg["max_mhz"]) if "min_mhz" in self.devcfg else None
        if self._wanted and full:
            # rozsah zapamatovaný od jiného zařízení (třeba 5 GHz u M2) by zařízení odmítalo
            # až do vypršení start_timeout – omezit na rozsah, který zařízení v CONFIGURATION hlásí
            lo, hi = max(self._wanted[0], full[0]), min(self._wanted[1], full[1])
            if hi - lo < 1:
                self.sink.log(tr("Range {lo:g}–{hi:g} MHz is outside this device ({dlo:g}–{dhi:g} MHz) – "
                                 "scanning the full device range", lo=self._wanted[0], hi=self._wanted[1],
                                 dlo=full[0], dhi=full[1]))
                self._wanted = None
            elif (lo, hi) != self._wanted:
                self.sink.log(tr("Range {lo:g}–{hi:g} MHz limited to {a:g}–{b:g} MHz (device range)",
                                 lo=self._wanted[0], hi=self._wanted[1], a=lo, b=hi))
                self._wanted = (lo, hi)
        if self._wanted:
            # když zařízení rozsah přesto odmítne, raději celý rozsah než opakování do start_timeout
            candidates = [self._wanted] + ([full] if full and full != self._wanted else [])
        elif full:
            candidates = [full]
        else:
            candidates = BAND_RANGES[guess_band(self._info)]
        rng = None
        for lo, hi in candidates:
            rng = self._set_range(ls, lo, hi)
            if rng:
                break
        if rng is None:
            raise AirViewError(tr("The device rejected the requested frequency range ({lo:g}–{hi:g} MHz).",
                                   lo=lo, hi=hi))
        self.sink.range(*rng)
        self._start_scan(ls)
        self._scan_started = time.monotonic()

    def _stop_scan(self, ls: LineSocket, timeout: float) -> None:
        """STOP SCAN před změnou rozsahu – stejně jako originální klient (setDesiredSpan)."""
        self._send(ls, "STOP SCAN: ")
        key, val, line = self._reply(ls, timeout)
        if key != "RESULT" or val not in ("", "0"):
            self.sink.log(tr("STOP SCAN: unexpected reply {line}", line=_short(line)))

    def _change_range(self, ls: LineSocket, lo: float, hi: float) -> LineSocket:
        self.sink.status(tr("Changing range to {lo}–{hi} MHz…", lo=f"{lo:g}", hi=f"{hi:g}"))
        try:
            # zařízení může ještě dokončovat průchod pásmem → delší limit
            self._stop_scan(ls, timeout=45.0)
            rng = self._set_range(ls, lo, hi, timeout=45.0)
            if rng is None:
                self.sink.status(tr("The device rejected range {lo:g}–{hi:g} MHz", lo=lo, hi=hi))
            else:
                self._wanted = (lo, hi)
                self.sink.range(*rng)
            self._start_scan(ls, timeout=45.0)
            self._scan_started = time.monotonic()
            return ls
        except (OSError, AirViewError) as exc:
            if self.halted:
                raise
            self._wanted = (lo, hi)
            self.sink.log(tr("Changing the range on the existing connection failed ({exc}), reconnecting", exc=exc))
            return self._reconnect()

    def _reconnect(self) -> LineSocket:
        """Nové spojení po výpadku – hned, dokud airView server ještě běží (bez klienta brzy
        skončí a zařízení se vrátí do AP). Když už port odmítá a web odpovídá, zapne se airView
        znovu přes airview.cgi (opakovaně – během návratu do AP ho zařízení ignoruje)."""
        with self._lock:
            if self._ls:
                self._ls.close()
                self._ls = None
        restart = None if self.cfg.skip_login else self._kick_airview
        return self._handshake_with_retry(timeout=max(self.cfg.start_timeout, 150.0), restart=restart)

    def _poll(self, ls: LineSocket, timeout: float) -> str | None:
        """Jako _recv, ale po `timeout` s bez celé odpovědi vrátí None."""
        try:
            line = ls.poll_line(timeout)
        except (OSError, AirViewError) as exc:
            if self.dbg:
                self.dbg.write("TCP", tr("read failed: {exc}", exc=exc))
            raise
        if line is not None:
            self._log_rx(line)
        return line

    def _frame_loop(self, ls: LineSocket) -> None:
        """Dotazování na snímky po vzoru originálního klienta (airview.jar, TCPConnection_v2):

        * posílá „GET FRAME: <číslo>“ – na začátku Long.MIN_VALUE, po první odpovědi číslo
          snímku + 1, pak číslo posledního nového snímku (nikdy prázdný argument); když nový
          snímek ještě není, zařízení odpoví „FRAME: <číslo>,“ bez hodnot,
        * dotazy v pevném rytmu s adaptivním intervalem (PollPacer) – zhruba jeden na snímek,
        * na odpověď čeká jen `reply_timeout` (2 s) a pak se zeptá znovu – server tak nikdy
          nevidí dlouhé ticho (to vyhodnotí jako nečinnost, skončí a zařízení se vrátí do AP),
        * zařízení občas přestane na spojení odpovídat (snímky přitom dál vznikají) – po
          `stall_timeout` s se naváže nové spojení,
        * opožděné odpovědi na dřívější dotazy se hned dočtou.
        """
        cfg = self.cfg
        nodata = self.devcfg.get("nodata", NODATA)
        last_nr = None
        new_frames = placeholders = not_ready = unanswered = lost_total = restarts = stalls = 0
        conn_frames = 0          # nové snímky na tomto spojení a rozsahu (nové spojení = sken od začátku)
        conn_replied = False     # zařízení na tomto spojení už něco odpovědělo
        deadline_cut = False     # spojení se přerušilo podle doby průchodu (first_lat), ne podle ticha
        first_lat = None         # za kolik s po START SCAN přišel první snímek tohoto rozsahu
        seq = FIRST_FRAME_SEQ
        pacer = PollPacer()
        t_new = t_reply = t_status = time.monotonic()
        self._restarted = False
        self.sink.status(tr("Waiting for the first frame…"))
        while not self.halted:
            pending = self._take_pending_range()
            if pending:
                if conn_frames and unanswered:
                    # spojení přestalo odpovídat – STOP SCAN by čekal až 45 s; nový rozsah rovnou
                    # s novým spojením
                    lo, hi = pending
                    self.sink.status(tr("Changing range to {lo}–{hi} MHz…", lo=f"{lo:g}", hi=f"{hi:g}"))
                    self.sink.log(tr("The device is not responding – the new range is set on a new connection"))
                    self._wanted = (lo, hi)
                    ls = self._reconnect()
                else:
                    ls = self._change_range(ls, *pending)
                self._restarted = False      # first_lat se níž nuluje tak jako tak
                seq = FIRST_FRAME_SEQ        # jako čerstvě připojený originální klient
                pacer = PollPacer()          # jiný rozsah = jiné tempo snímků
                last_nr = first_lat = None
                new_frames = placeholders = unanswered = conn_frames = 0
                conn_replied = False
                t_new = t_reply = time.monotonic()
                continue

            t0 = time.monotonic()
            try:
                self._send(ls, f"GET FRAME: {seq}")
                line = self._poll(ls, cfg.reply_timeout)
                if line is None:
                    unanswered += 1
                    lost_total += 1
                    silent = time.monotonic() - t_reply
                    if self.dbg:
                        self.dbg.write("TCP", tr("no reply within {t:g} s ({n}× in a row, silent for {s:.1f} s) – asking again",
                                                 t=cfg.reply_timeout, n=unanswered, s=silent))
                    stalled = silent >= cfg.stall_timeout
                    if stalled and not conn_frames:
                        # před prvním snímkem spojení zařízení prochází pásmo a mlčí (průchod může
                        # trvat i přes 45 s a zařízení během něj občas odpovídat) – rozhoduje délka
                        # ticha; je-li známo, jak dlouho průchod trval minule, čeká se navíc nejdéle
                        # zhruba dvakrát tak dlouho od START SCAN
                        stalled = silent >= cfg.first_stall_timeout
                        if first_lat is not None and not stalled:
                            allow = max(cfg.stall_timeout, 2 * first_lat + cfg.reply_timeout)
                            stalled = deadline_cut = time.monotonic() - self._scan_started >= allow
                    if not stalled:
                        self.sink.status(tr("The device has not responded for {s:.0f} s – asking again…", s=silent))
                        continue
                    stalls += 1
                    raise AirViewError(trn("The device did not answer {n} requests in a row ({s:.0f} s).",
                                            unanswered, n=unanswered, s=silent))
            except (OSError, AirViewError) as exc:
                if self.halted:
                    return
                if restarts >= cfg.max_restarts:
                    raise AirViewError(tr("The device stopped sending data.\n{exc}", exc=exc)) from exc
                restarts += 1
                self.sink.log(tr("{exc} – opening a new connection ({n}/{max})", exc=exc, n=restarts, max=cfg.max_restarts))
                if deadline_cut and conn_replied:
                    # zařízení odpovídalo, jen průchod možná trvá déle než minule – další spojení
                    # počká dvakrát déle (jinak by se každý delší průchod přerušil na stejném
                    # místě); od ~22 s rozhoduje už jen ticho (first_stall_timeout)
                    first_lat *= 2
                deadline_cut = conn_replied = False
                ls = self._reconnect()
                if self._restarted:              # nově spuštěný airView – dobu průchodu změřit znovu
                    first_lat = None
                    self._restarted = False
                seq = FIRST_FRAME_SEQ
                last_nr = None
                # zařízení po START SCAN začíná průchod pásmem znovu – první snímek může trvat
                # déle než stall_timeout, jako po připojení
                unanswered = placeholders = conn_frames = 0
                pacer = PollPacer()
                t_reply = time.monotonic()
                continue

            if unanswered:
                self.sink.log(trn("The device responds again (after {n} unanswered requests)", unanswered,
                                  n=unanswered))
                self.sink.status(tr("Scanning…") if conn_frames else tr("Waiting for the first frame…"))
                unanswered = 0
            while line is not None:              # odpověď + další, které už dorazily
                t_reply = now = time.monotonic()
                conn_replied = True
                key, val = split_reply(line)
                nr = frame_number(val) if key == "FRAME" else None
                if nr is not None:
                    if seq == FIRST_FRAME_SEQ:
                        seq = nr + 1
                    elif nr >= seq or seq - nr > 100:
                        seq = nr
                    parsed = parse_frame(val)
                    vals = parsed[1] if parsed else None
                    if vals is None:                                  # „FRAME: n,“ – nic nového
                        not_ready += 1
                        pacer.not_ready()
                    elif last_nr is not None and last_nr - 100 <= nr <= last_nr:
                        not_ready += 1                                # stejný/starší snímek
                        pacer.not_ready()
                    elif np.all(vals <= nodata):
                        pacer.not_ready()
                        placeholders += 1
                        if placeholders in (1, 20) or placeholders % 100 == 0:
                            self.sink.log(tr("Frame {nr} has no data yet (all {nodata:g}), waiting… ({n}×)",
                                             nr=nr, nodata=nodata, n=placeholders))
                        if conn_frames == 0 and now - t_status >= 1.0:
                            t_status = now
                            self.sink.status(tr("Waiting for the first frame – the device is sweeping the band… {t:.0f} s",
                                                t=now - self._scan_started))
                    else:
                        old_interval = pacer.interval
                        pacer.new_frame(now)
                        if self.dbg and abs(pacer.interval - old_interval) >= 0.0005:
                            self.dbg.write("PACE", tr("request interval {a:.0f} → {b:.0f} ms",
                                                      a=old_interval * 1000, b=pacer.interval * 1000))
                        new_frames += 1
                        conn_frames += 1
                        restarts = 0
                        if new_frames <= 5 or new_frames % 100 == 0:
                            empty = int(np.count_nonzero(vals <= nodata))
                            self.sink.log(tr(
                                "Frame {nr}: {n} values, {lo:g} to {hi:g} dBm, {empty} without data, +{dt:.1f} s",
                                nr=nr, n=vals.size, lo=vals[vals > nodata].min(), hi=vals.max(),
                                empty=empty, dt=now - t_new))
                            if new_frames % 100 == 0 and self.dbg:
                                self.dbg.write("STAT", tr(
                                    "{new} new frames, {nr} \"nothing new\" replies, {lost} unanswered requests, "
                                    "{stalls}× reconnected, request interval {iv:.0f} ms",
                                    new=new_frames, nr=not_ready, lost=lost_total, stalls=stalls,
                                    iv=pacer.interval * 1000))
                        if conn_frames == 1:
                            lat = now - self._scan_started
                            first_lat = lat if first_lat is None else max(first_lat, lat)
                            self.sink.status(tr("Scanning…"))
                        t_new = now
                        last_nr = nr
                        self.sink.frame(time.time(), nr, vals)
                elif key == "SCAN RANGE" and parse_range(val):
                    self.sink.range(*parse_range(val))
                line = self._poll(ls, 0)
            # pevný rytmus jako java.util.Timer.scheduleAtFixedRate (bez dohánění zpoždění)
            delay = t0 + pacer.interval - time.monotonic()
            if delay > 0:
                self._halt.wait(delay)


class PollPacer:
    """Interval dotazů GET FRAME – stejný algoritmus jako originální klient
    (TCPConnection_v2.processFrameMessage + java.util.Timer.scheduleAtFixedRate).

    Začíná na 100 ms. Když na jeden nový snímek připadne víc než jedna odpověď „nic nového“,
    interval se prodlouží (+30/+50 ms, nebo rovnou na dobu mezi snímky). Když 2 s nepřišla
    žádná zbytečná odpověď, zkracuje se o 40 (u 100 ms o 10) ms. Ustálí se tak zhruba na
    jednom dotazu na snímek."""
    REQUESTED = 0.100
    MINIMUM = 0.020
    MAXIMUM = 2.0          # pojistka (originál horní mez nemá)

    def __init__(self):
        now = time.monotonic()
        self.interval = self.REQUESTED
        self.dups = 0
        self.t_frame: float | None = None
        self.last_increase = self.last_decrease = now
        self.last_was_increase = False

    def not_ready(self) -> None:
        self.dups += 1

    def new_frame(self, now: float) -> None:
        if self.t_frame is not None:
            gap = now - self.t_frame
            old = self.interval
            if self.dups > 1:
                if gap < old:
                    new = old + 0.030
                elif gap - old > 0.050:
                    new = old + 0.050
                else:
                    new = gap
                new = min(max(new, self.MINIMUM), self.MAXIMUM)
                if abs(new - old) > 1e-6:
                    self.interval = new
                    self.last_was_increase = True
                    self.last_increase = now
            else:
                if (not self.last_was_increase and self.dups == 0 and gap <= old
                        and now - self.last_increase >= 2.0 and now - self.last_decrease >= 2.0):
                    new = old - 0.010 if old - 0.040 < self.REQUESTED else old - 0.040
                    new = max(new, self.MINIMUM)
                    if abs(new - old) > 1e-6:
                        self.interval = new
                        self.last_decrease = now
                self.last_was_increase = False
        self.dups = 0
        self.t_frame = now


class SpectrumSimulator:
    """Generátor realistických dat pro demo a testy."""

    SIGNALS = [  # střed MHz, šířka MHz, úroveň dBm, pravděpodobnost výskytu
        (5000, 3, -90, 1.0),
        (5200, 40, -93, 0.25),
        (5320, 20, -84, 0.35),
        (5370, 10, -96, 0.6),
        (5500, 20, -72, 0.55),
        (5600, 20, -52, 0.8),
        (5660, 20, -80, 0.3),
        (5860, 4, -66, 0.08),
        (2437, 20, -70, 0.6),
    ]

    def __init__(self, f0_mhz: float, f1_mhz: float, bins: int, seed: int | None = None):
        self.f = f0_mhz + (np.arange(bins) + 0.5) * (f1_mhz - f0_mhz) / bins
        self.rng = np.random.default_rng(seed)

    def next(self) -> np.ndarray:
        f = self.f
        floor = -108 + 1.5 * np.sin((f - f[0]) / 170.0)
        p = 10 ** ((floor + self.rng.normal(0, 2.5, f.size)) / 10)
        for center, width, level, duty in self.SIGNALS:
            if self.rng.random() < duty:
                shape = 1.0 / (1.0 + ((f - center) / (width / 2)) ** 8)
                lvl = level + self.rng.normal(0, 4) + self.rng.normal(0, 2, f.size)
                p += shape * 10 ** (lvl / 10)
        return np.round(10 * np.log10(p)).astype(np.float32)


DEMO_CONFIG = {
    "model": "DEMO", "min_mhz": 4920.0, "max_mhz": 6100.0, "resolution_mhz": 0.3125, "nodata": NODATA,
    "bands": [(5725.0, 5825.0, "5.725-5.825 (U-NII Upper Band)"),
              (5150.0, 5250.0, "5.150-5.250 (U-NII Lower Band)"),
              (5250.0, 5350.0, "5.250-5.350 (U-NII Middle Band)"),
              (5470.0, 5725.0, "5.470-5.725 (U-NII Worldwide)")]
             + [(f, f + 100.0, f"{f / 1000:.3f}-{(f + 100) / 1000:.3f}") for f in range(5000, 6100, 100)],
}


class DemoSource(Source):
    supports_range = True

    def work(self) -> None:
        cfg = DEMO_CONFIG
        self.sink.device(tr("DEMO – simulated data"))
        self.sink.config(cfg)
        self.sink.status(tr("Demo mode"))
        lo, hi = cfg["min_mhz"], cfg["max_mhz"]
        sim = None
        nr = 0
        while not self.halted:
            pending = self._take_pending_range()
            if pending or sim is None:
                if pending:
                    lo = max(cfg["min_mhz"], pending[0])
                    hi = min(cfg["max_mhz"], pending[1])
                self.sink.range(lo * 1e6, hi * 1e6)
                sim = SpectrumSimulator(lo, hi, max(16, int(round((hi - lo) / cfg["resolution_mhz"]))))
            nr += 1
            self.sink.frame(time.time(), nr, sim.next())
            self._halt.wait(0.25)


class ReplaySource(Source):
    def __init__(self, sink: Sink, path: str, speed: float = 1.0):
        super().__init__(sink)
        self.path = path
        self.speed = speed

    def work(self) -> None:
        self.sink.device(tr("Recording {name}", name=os.path.basename(self.path)))
        self.sink.status(tr("Playing recording…"))
        rng = requested = None
        pending_rng = None                          # SCAN RANGE, ke kterému ještě nepřišel snímek
        pending_bins = None                         # počet hodnot platný před pending_rng
        tail = None                                 # poslední řádek bez konce (ts, val)
        res_mhz = None                              # rozlišení z CONFIGURATION (MHz na hodnotu)
        nodata = NODATA
        last_nr = last_vals = prev_ts = None
        count = 0
        # Snímek s jiným počtem hodnot bez nového SCAN RANGE / CONFIGURATION je skoro vždy useknutý
        # řádek (pád, zabitý proces, plný disk) – v okně by smazal všechna data (model se při jiném
        # počtu binů založí znovu). Podrží se proto stranou a pustí se, jen když ho další snímek potvrdí.
        bins = None                                 # počet hodnot posledního puštěného snímku
        held = None                                 # (ts, nr, vals) čekající na potvrzení

        def emit(ts, nr, vals) -> None:
            nonlocal rng, pending_rng, prev_ts, count, bins
            if pending_rng is not None:
                rng, pending_rng = pending_rng, None
                self.sink.range(*rng)
            elif rng is None:
                if requested:
                    rng = requested
                else:
                    rng = (0.0, len(vals) * 1e6)
                    self.sink.log(tr("The recording lacks the frequency range – the X axis shows bin numbers."))
                self.sink.range(*rng)
            if prev_ts is not None:
                delay = (ts - prev_ts) / self.speed if self.speed > 0 else 0.01
                self._halt.wait(min(max(delay, 0.0), 5.0))
            prev_ts = ts
            bins = vals.size
            self.sink.frame(ts, nr, vals)
            count += 1

        def drop_held() -> None:
            nonlocal held
            if held is not None:
                self.sink.log(trn("Frame {nr} has {n} values instead of {m} (damaged line?) – skipped",
                                  held[2].size, nr=held[1], n=fmt_num(held[2].size), m=fmt_num(bins)))
                held = None

        try:
            fh = open(self.path, encoding="ascii", errors="replace")
        except OSError as exc:
            raise AirViewError(tr("Cannot open the recording {path}: {msg}", path=self.path,
                                  msg=exc.strerror or exc)) from None
        with fh:
            for raw in fh:
                if self.halted:
                    return
                if "\x01" not in raw:
                    continue
                ts_s, line = raw.split("\x01", 1)
                try:
                    ts = float(ts_s)
                except ValueError:
                    continue
                key, val = split_reply(line.strip())
                if key == "CONFIGURATION":           # i po každém novém spojení – počet hodnot se nemění
                    drop_held()
                    cfg = parse_configuration(val)
                    nodata = cfg.get("nodata", nodata)
                    res_mhz = cfg.get("resolution_mhz", res_mhz)
                    self.sink.config(cfg)
                elif key == "REQUEST RANGE":
                    requested = parse_range(val)
                elif key == "SCAN RANGE" and parse_range(val):
                    drop_held()
                    new = parse_range(val)
                    # do okna až s prvním snímkem: nahrávka může skončit dřív (F9 během prvního
                    # průchodu pásmem) a nový rozsah bez dat by v okně smazal všechno
                    if new == rng:                   # zpět na platný rozsah (nebo stejný znovu)
                        if pending_rng is not None:
                            bins, pending_rng = pending_bins, None
                    elif new != pending_rng:         # jiný rozsah → jiný počet hodnot je v pořádku
                        if pending_rng is None:
                            pending_bins = bins
                        pending_rng, bins = new, None
                elif key == "FRAME" and not raw.endswith("\n"):
                    tail = (ts, val)                 # zápis se přerušil (i uprostřed čísla: -105 → -10)
                elif key == "FRAME":
                    parsed = parse_frame(val)
                    if not parsed:
                        continue
                    nr, vals = parsed
                    if np.all(vals <= nodata):
                        continue
                    if nr == last_nr and last_vals is not None and np.array_equal(vals, last_vals):
                        continue
                    last_nr, last_vals = nr, vals
                    if bins is not None and vals.size != bins:
                        if held is not None and held[2].size == vals.size:
                            emit(*held)             # dva snímky po sobě – počet hodnot se opravdu změnil
                            held = None
                        else:
                            drop_held()
                            held = (ts, nr, vals)
                            continue
                    else:
                        drop_held()
                    emit(ts, nr, vals)
        drop_held()
        if tail is not None:
            parsed = parse_frame(tail[1]) if count == 0 else None
            # jediný snímek souboru bez konce řádku: přehraje se, jen když má počet hodnot, který
            # odpovídá rozsahu a rozlišení (jinak je to useknutý zápis)
            ok = bool(parsed) and not np.all(parsed[1] <= nodata)
            span = pending_rng or rng or requested
            if ok and span and res_mhz:
                ok = abs(parsed[1].size - (span[1] - span[0]) / 1e6 / res_mhz) < 1
            if ok:
                self.sink.log(tr("The only frame of the recording has no line end – it may be incomplete"))
                emit(tail[0], *parsed)
            else:
                self.sink.log(tr("The last line of the recording is incomplete – skipped"))
        if pending_rng is not None and rng is not None:
            self.sink.log(tr("The recording ends with a range change without data – skipped"))
        if count == 0:
            raise AirViewError(tr("The file contains no frames (FRAME)."))
        self.sink.status(trn("Playback finished ({n} frames)", count, n=fmt_num(count)))
