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
      GET FRAME: \\n                      -> FRAME: <číslo>,<dBm>,<dBm>,...

    Hned po START SCAN zařízení vrací snímek 0 se samými -150 (ještě nemá data)
    a první skutečný snímek může trvat i desítky sekund (ladí rádio přes celé pásmo).

Formát nahrávky (kompatibilní s py-ubnt-airviewer):  <unix_ts>\\x01<řádek>\\n
"""
from __future__ import annotations

import http.cookiejar
import json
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


class AirViewError(Exception):
    """Chyba se srozumitelnou zprávou pro uživatele."""


class _Interrupt(Exception):
    """Čekání na odpověď přerušené požadavkem na změnu rozsahu."""


# --------------------------------------------------------------------------- #
#  Frekvenční rozsahy
# --------------------------------------------------------------------------- #
# (popis, od MHz, do MHz);  None = celý rozsah zařízení, -1 = vlastní
RANGE_PRESETS = [
    ("Celý rozsah zařízení", None, None),
    ("5 GHz – 5150–5875 MHz", 5150, 5875),
    ("5 GHz – U-NII-1 (5150–5250 MHz)", 5150, 5250),
    ("5 GHz – U-NII-2 (5250–5350 MHz)", 5250, 5350),
    ("5 GHz – U-NII-2e (5470–5725 MHz)", 5470, 5725),
    ("5 GHz – U-NII-3 (5725–5875 MHz)", 5725, 5875),
    ("2,4 GHz (2402–2497 MHz)", 2402, 2497),
    ("Vlastní (od – do)", -1, -1),
]

# Když zařízení nepošle CONFIGURATION: nejdřív široký rozsah, pak užší.
BAND_RANGES = {
    "5": [(4900, 6100), (5150, 5875), (5470, 5725)],
    "2": [(2300, 2500), (2402, 2497)],
    "3": [(3300, 3800), (3400, 3700)],
    "9": [(902, 928)],
}

NODATA = -150.0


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


def parse_range(val: str):
    try:
        lo, hi = (float(x) for x in val.replace(" ", "").split(",")[:2])
    except ValueError:
        return None
    if hi <= lo:
        return None
    return lo, hi


def _num(text: str):
    try:
        return float(text)
    except ValueError:
        return None


def parse_configuration(val: str) -> dict:
    """Rozebere odpověď CONFIGURATION na CONNECT (viz docstring modulu)."""
    fields = [f.strip() for f in val.split(",")]
    cfg: dict = {}
    if len(fields) > 6:
        cfg["firmware"] = fields[1]
        cfg["model"] = fields[4] or fields[5]
        cfg["mac"] = fields[6].replace(":", "").upper()
    for i, fld in enumerate(fields):
        if "|" not in fld:
            continue
        items = [p.split("|") for p in fld.split("~") if p]
        if not items or any(len(p) != 3 for p in items):
            continue
        firsts = [_num(p[0]) for p in items]
        if any(x is None for x in firsts):
            continue
        if all(x > 1e7 for x in firsts):              # pásma: od_Hz|do_Hz|název
            cfg["bands"] = [(float(p[0]) / 1e6, float(p[1]) / 1e6, p[2]) for p in items]
            res = _num(fields[i + 1]) if i + 1 < len(fields) else None
            if res and 1e3 <= res <= 1e8:
                cfg["resolution_mhz"] = res / 1e6
        else:                                          # kanály: číslo|frekvence_Hz|šířka_Hz
            try:
                cfg["channels"] = [(int(p[0]), float(p[1]) / 1e6) for p in items]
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
    return line if len(line) <= limit else f"{line[:limit]}… ({len(line)} znaků)"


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
        self.opener = urllib.request.build_opener(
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
                raise AirViewError("Neplatné uživatelské jméno nebo heslo.")
            on_login_page = "login.cgi" in url and ('type="password"' in low or "name=\"password\"" in low)
            if not on_login_page:
                return
        raise AirViewError("Přihlášení se nezdařilo – zařízení stále vrací přihlašovací stránku.")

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
                raise AirViewError("Zařízení nepodporuje airView (/airview.cgi nenalezeno).") from exc
            self.request("/airview.cgi?start=1")


# --------------------------------------------------------------------------- #
#  TCP – řádkový protokol
# --------------------------------------------------------------------------- #
class LineSocket:
    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.buf = b""

    def send(self, line: str) -> None:
        self.sock.sendall(line.encode("ascii"))

    def readline(self, timeout: float, on_wait=None) -> str:
        """Přečte řádek. `on_wait(sekund)` se volá zhruba každé 2 s čekání."""
        start = time.monotonic()
        deadline = start + timeout
        while b"\n" not in self.buf:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AirViewError(f"Zařízení neodpovědělo do {timeout:.0f} s.")
            self.sock.settimeout(min(remaining, 2.0))
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                if on_wait:
                    on_wait(time.monotonic() - start)
                continue
            if not chunk:
                raise AirViewError("Zařízení ukončilo spojení.")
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

    def __init__(self, path: str):
        self.path = path
        self.fh = open(path, "a", encoding="utf-8", errors="replace", newline="\n")
        self.size = 0
        self._last_frame = None
        self._repeats = 0
        self._lock = threading.Lock()

    def write(self, kind: str, text: str) -> None:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S") + f".{int(time.time() * 1000) % 1000:03d}"
        line = f"{stamp} {kind:<6} {text}\n"
        with self._lock:
            if self.fh.closed:
                return
            self.fh.write(line)
            self.fh.flush()
            self.size += len(line)

    def recv(self, line: str) -> None:
        if line.startswith("FRAME"):
            if line == self._last_frame:
                self._repeats += 1
                self.write("<", f"FRAME stejný jako předchozí (opakování {self._repeats}, {len(line)} znaků)")
                return
            self._last_frame, self._repeats = line, 0
            if self.size > self.MAX_FULL:
                nr = line.split(":", 1)[1].split(",", 1)[0].strip()
                self.write("<", f"FRAME {nr} ({line.count(',')} hodnot, log už je velký – zkráceno)")
                return
        self.write("<", line)

    def close(self) -> None:
        with self._lock:
            self.fh.close()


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
        self.dbg.write("END", "konec relace")
        self.dbg.close()
        self.inner.finished()


class Recorder:
    def __init__(self, path: str):
        self.path = path
        self.fh = open(path, "a", encoding="ascii", errors="replace", newline="\n")

    def write(self, line: str) -> None:
        self.fh.write(f"{time.time()}\x01{line}\n")

    def close(self) -> None:
        self.fh.close()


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
    first_frame_timeout: float = 120.0   # první snímek po START SCAN může trvat dlouho
    frame_timeout: float = 60.0


class LiveSource(Source):
    supports_range = True

    def __init__(self, sink: Sink, cfg: LiveConfig):
        super().__init__(sink)
        self.cfg = cfg
        self._ui = sink               # přímo do GUI (protokolové řádky jdou do logu zvlášť)
        self.dbg: DebugLog | None = None
        if cfg.debug_path:
            try:
                self.dbg = DebugLog(cfg.debug_path)
            except OSError:
                self.dbg = None
        if self.dbg:
            from . import __version__
            self.sink = _TeeSink(sink, self.dbg)
            c = dataclasses.replace(cfg, password="***")
            self.dbg.write("START", f"AirViewer {__version__} – ladicí log, nastavení: {c}")
        self.rec: Recorder | None = None
        self._ls: LineSocket | None = None
        self._info: dict = {}
        self.devcfg: dict = {}
        self._wanted: tuple[float, float] | None = cfg.range_mhz
        self._raw_logged = 0
        self._scan_started = time.monotonic()

    # ---- vlákno ----
    def work(self) -> None:
        cfg = self.cfg
        if cfg.record_path:
            self.rec = Recorder(cfg.record_path)
            self.sink.log(f"Nahrávám data do {cfg.record_path}")
        ls = None
        if not cfg.skip_login:
            # airView může na zařízení ještě běžet (čeká na klienta až 90 s) – zkusit rovnou
            ls = self._try_existing()
        if ls is None:
            if not cfg.skip_login:
                session = self._login()
                self._info = session.device_info()
                if self._info:
                    self.sink.log(f"Zařízení: {self._info}")
                self.sink.device(self._describe(self._info))
                self.sink.status("Zapínám airView na zařízení…")
                session.start_airview()
                self.sink.log("airview.cgi: start=1 odesláno – zařízení přepíná rádio, "
                              "chvíli může být úplně nedostupné")
                self._halt.wait(2.0)
            else:
                self.sink.device(self._describe(self._info))
            ls = self._handshake_with_retry()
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
    def _describe(self, info: dict) -> str:
        name = info.get("model") or info.get("hostname") or self.cfg.host
        if info.get("mac"):
            name += f" ({info['mac']})"
        return f"{name} na ubnt://{self.cfg.host}:{self.cfg.airview_port}"

    def _login(self) -> WebSession:
        cfg = self.cfg
        schemes = ["https", "http"] if cfg.scheme == "auto" else [cfg.scheme]
        last = ""
        for scheme in schemes:
            if self.halted:
                raise AirViewError("Přerušeno.")
            trace = (lambda text: self.dbg.write("HTTP", text)) if self.dbg else None
            session = WebSession(cfg.host, scheme, cfg.web_port, trace=trace)
            self.sink.status(f"Přihlašuji se k {session.base} …")
            self.sink.log(f"Přihlášení: {session.base}/login.cgi (uživatel {cfg.username})")
            try:
                session.login(cfg.username, cfg.password)
                self.sink.log("Přihlášení OK")
                return session
            except AirViewError:
                raise
            except urllib.error.HTTPError as exc:
                last = f"{session.base}: HTTP {exc.code} {exc.reason}"
            except (urllib.error.URLError, OSError) as exc:
                last = f"{session.base}: {getattr(exc, 'reason', exc)}"
            self.sink.log(f"Chyba: {last}")
        raise AirViewError(f"Nelze se připojit k webovému rozhraní zařízení.\n{last}")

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
                self.dbg.write("TCP", f"čtení selhalo: {exc}")
            raise
        if self.rec:
            self.rec.write(line)
        if self.dbg:
            self.dbg.recv(line)
        if not line.startswith("FRAME"):
            self._ui.log(f"< {_short(line)}")
        elif self._raw_logged < 2:
            self._raw_logged += 1
            self._ui.log(f"< {_short(line, 160)}")
        return line

    def _connect(self, timeout: float) -> socket.socket:
        cfg = self.cfg
        t0 = time.monotonic()
        try:
            sock = socket.create_connection((cfg.host, cfg.airview_port), timeout=timeout)
        except OSError as exc:
            if self.dbg:
                self.dbg.write("TCP", f"spojení s {cfg.host}:{cfg.airview_port} selhalo po "
                                      f"{time.monotonic() - t0:.1f} s: {exc!r}")
            raise
        if self.dbg:
            self.dbg.write("TCP", f"spojeno s {cfg.host}:{cfg.airview_port} za {time.monotonic() - t0:.2f} s "
                                  f"(lokálně {sock.getsockname()[0]}:{sock.getsockname()[1]})")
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
            self.sink.log(f"Zařízení odmítlo rozsah {lo:g}–{hi:g} MHz")
            return None
        return lo * 1e6, hi * 1e6

    def _start_scan(self, ls: LineSocket, timeout: float = 15.0) -> None:
        self._send(ls, "START SCAN: ")
        key, val, line = self._reply(ls, timeout)
        if is_error_reply(line) or (key == "RESULT" and val not in ("", "0")):
            raise AirViewError(f"Zařízení odmítlo spustit skenování: {line}")

    def _try_existing(self) -> LineSocket | None:
        cfg = self.cfg
        self.sink.status(f"Zkouším, jestli airView na {cfg.host} už běží…")
        try:
            sock = self._connect(3)
        except OSError:
            return None
        ls = LineSocket(sock)
        with self._lock:
            self._ls = ls
        try:
            self._handshake(ls)
        except (OSError, AirViewError) as exc:
            self.sink.log(f"airView port je otevřený, ale spojení selhalo: {exc}")
            with self._lock:
                ls.close()
                self._ls = None
            return None
        self.sink.log("airView už na zařízení běžel – připojeno rovnou, bez nového přepínání rádia")
        return ls

    def _web_diag(self) -> str:
        cfg = self.cfg
        port = cfg.web_port or (80 if cfg.scheme == "http" else 443)
        try:
            socket.create_connection((cfg.host, port), timeout=2).close()
            return f"Diagnostika: web zařízení (port {port}) odpovídá – čeká se jen na airView server"
        except OSError:
            return (f"Diagnostika: web zařízení (port {port}) NEODPOVÍDÁ – zařízení je dočasně "
                    f"celé nedostupné (přepíná rádio)")

    def _handshake_with_retry(self) -> LineSocket:
        cfg = self.cfg
        t_start = time.monotonic()
        deadline = t_start + cfg.start_timeout
        last_diag = t_start
        self.sink.status(f"Připojuji se k airView serveru {cfg.host}:{cfg.airview_port} …")
        while True:
            if self.halted:
                raise AirViewError("Přerušeno.")
            ls = None
            try:
                sock = self._connect(4)
                ls = LineSocket(sock)
                with self._lock:
                    self._ls = ls
                self._handshake(ls)
                return ls
            except (OSError, AirViewError) as exc:
                if self.halted:
                    raise AirViewError("Přerušeno.") from exc
                if ls:
                    with self._lock:
                        ls.close()
                        self._ls = None
                now = time.monotonic()
                self.sink.log(f"airView zatím neodpovídá ({now - t_start:.0f} s): {exc}")
                if now - last_diag >= 12:
                    last_diag = now
                    self.sink.log(self._web_diag())
                if now > deadline:
                    raise AirViewError(
                        f"airView server {cfg.host}:{cfg.airview_port} neodpovídá ani po "
                        f"{cfg.start_timeout:.0f} s.\n{exc}\n\n"
                        "Zařízení bývá při přepínání rádia chvíli úplně nedostupné. Pokud je ve webu "
                        "zařízení „Wireless Mode: Spectrum Analyzer“, zkus Soubor → Připojit znovu (F5) – "
                        "AirViewer se připojí rovnou. Případně prodluž „Čekat na start airView“ "
                        "v rozšířeném nastavení."
                    ) from exc
                self.sink.status(f"Čekám, až zařízení spustí airView… {now - t_start:.0f} / "
                                 f"{cfg.start_timeout:.0f} s")
                self._halt.wait(1.0)

    def _handshake(self, ls: LineSocket) -> None:
        self._send(ls, "CONNECT: ")
        key, val, line = self._reply(ls)
        if key == "CONFIGURATION":
            self.devcfg = parse_configuration(val)
            d = self.devcfg
            self.sink.log(
                f"Konfigurace: {d.get('model', '?')}, firmware {d.get('firmware', '?')}, "
                f"rozsah {d.get('min_mhz', '?')}–{d.get('max_mhz', '?')} MHz, "
                f"rozlišení {d.get('resolution_mhz', 0) * 1000:g} kHz, "
                f"{len(d.get('bands', []))} pásem, {len(d.get('channels', []))} kanálů")
            self.sink.config(self.devcfg)
            if not self._info and d.get("model"):
                self.sink.device(self._describe({"model": d["model"], "mac": d.get("mac", "")}))
        elif is_error_reply(line):
            raise AirViewError(f"Zařízení odmítlo spojení: {line}")

        if self._wanted:
            candidates = [self._wanted]
        elif "min_mhz" in self.devcfg:
            candidates = [(self.devcfg["min_mhz"], self.devcfg["max_mhz"])]
        else:
            candidates = BAND_RANGES[guess_band(self._info)]
        rng = None
        for lo, hi in candidates:
            rng = self._set_range(ls, lo, hi)
            if rng:
                break
        if rng is None:
            raise AirViewError(f"Zařízení odmítlo požadovaný frekvenční rozsah ({lo:g}–{hi:g} MHz).")
        self.sink.range(*rng)
        self._start_scan(ls)
        self._scan_started = time.monotonic()

    def _change_range(self, ls: LineSocket, lo: float, hi: float) -> LineSocket:
        self.sink.status(f"Měním rozsah na {lo:g}–{hi:g} MHz…")
        try:
            # zařízení může ještě dokončovat průchod pásmem → delší limit
            rng = self._set_range(ls, lo, hi, timeout=45.0)
            if rng is None:
                self.sink.status(f"Zařízení rozsah {lo:g}–{hi:g} MHz odmítlo")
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
            self.sink.log(f"Změna rozsahu na stávajícím spojení selhala ({exc}), připojuji znovu")
            return self._reconnect()

    def _reconnect(self) -> LineSocket:
        with self._lock:
            if self._ls:
                self._ls.close()
                self._ls = None
        try:
            return self._handshake_with_retry()
        except AirViewError:
            if self.cfg.skip_login or self.halted:
                raise
        # zařízení po odpojení airView ukončilo – zapnout znovu přes web
        self.sink.log("airView server neodpovídá – zapínám airView znovu přes web")
        session = self._login()
        session.start_airview()
        self._halt.wait(2.0)
        return self._handshake_with_retry()

    def _on_wait(self, elapsed: float, have_data: bool) -> None:
        if self.halted:
            raise AirViewError("Přerušeno.")
        with self._lock:
            if self._pending_range:
                raise _Interrupt()
        if have_data:
            self.sink.status(f"Čekám na další snímek ze zařízení… {elapsed:.0f} s")
        else:
            total = time.monotonic() - self._scan_started
            self.sink.status(f"Čekám na první snímek – zařízení prochází pásmo… {total:.0f} s")

    def _frame_loop(self, ls: LineSocket) -> None:
        nodata = self.devcfg.get("nodata", NODATA)
        last_nr = last_vals = None
        new_frames = placeholders = dups = 0
        reconnects = 0
        t_new = time.monotonic()
        self.sink.status("Čekám na první snímek…")
        while not self.halted:
            pending = self._take_pending_range()
            if pending:
                ls = self._change_range(ls, *pending)
                last_nr = last_vals = None
                new_frames = placeholders = dups = 0
                t_new = time.monotonic()
                continue

            have_data = new_frames > 0
            timeout = self.cfg.frame_timeout if have_data else self.cfg.first_frame_timeout
            t0 = time.monotonic()
            try:
                self._send(ls, "GET FRAME: ")
                line = self._recv(ls, timeout, lambda el: self._on_wait(el, have_data))
            except _Interrupt:
                continue        # změna rozsahu – starou odpověď přeskočí _reply()
            except (OSError, AirViewError) as exc:
                if self.halted:
                    return
                limit = 2 if have_data else 1
                if reconnects >= limit:
                    hint = "" if have_data else (
                        "\n\nZkus menší frekvenční rozsah – celé pásmo může zařízení procházet velmi dlouho.")
                    raise AirViewError(f"Zařízení přestalo posílat data.\n{exc}{hint}") from exc
                reconnects += 1
                self.sink.log(f"{exc} – zkouším se připojit znovu ({reconnects}/{limit})")
                ls = self._reconnect()
                last_nr = last_vals = None
                continue

            key, val = split_reply(line)
            wait = 0.25
            if key == "FRAME" and (parsed := parse_frame(val)):
                nr, vals = parsed
                if np.all(vals <= nodata):
                    placeholders += 1
                    if placeholders in (1, 20) or placeholders % 100 == 0:
                        self.sink.log(f"Snímek {nr} zatím bez dat (samé {nodata:g}), čekám… ({placeholders}×)")
                elif nr == last_nr and last_vals is not None and np.array_equal(vals, last_vals):
                    dups += 1
                else:
                    now = time.monotonic()
                    new_frames += 1
                    reconnects = 0
                    if new_frames <= 5 or new_frames % 100 == 0:
                        empty = int(np.count_nonzero(vals <= nodata))
                        self.sink.log(
                            f"Snímek {nr}: {vals.size} hodnot, {vals[vals > nodata].min():g} až "
                            f"{vals.max():g} dBm, {empty} bez dat, +{now - t_new:.1f} s")
                    if new_frames == 1:
                        self.sink.status("Skenuji…")
                    t_new = now
                    last_nr, last_vals = nr, vals
                    self.sink.frame(time.time(), nr, vals)
                    wait = 0.05
            elif key == "SCAN RANGE" and parse_range(val):
                self.sink.range(*parse_range(val))
            elapsed = time.monotonic() - t0
            if elapsed < wait:
                self._halt.wait(wait - elapsed)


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
        self.sink.device("DEMO – simulovaná data")
        self.sink.config(cfg)
        self.sink.status("Demo režim")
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
        self.sink.device(f"Záznam {os.path.basename(self.path)}")
        self.sink.status("Přehrávám záznam…")
        rng = requested = None
        nodata = NODATA
        last_nr = last_vals = prev_ts = None
        count = 0
        with open(self.path, encoding="ascii", errors="replace") as fh:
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
                if key == "CONFIGURATION":
                    cfg = parse_configuration(val)
                    nodata = cfg.get("nodata", nodata)
                    self.sink.config(cfg)
                elif key == "REQUEST RANGE":
                    requested = parse_range(val)
                elif key == "SCAN RANGE" and parse_range(val):
                    rng = parse_range(val)
                    self.sink.range(*rng)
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
                    if rng is None:
                        if requested:
                            rng = requested
                        else:
                            rng = (0.0, len(vals) * 1e6)
                            self.sink.log("V záznamu chybí frekvenční rozsah – osa X ukazuje čísla binů.")
                        self.sink.range(*rng)
                    if prev_ts is not None:
                        delay = (ts - prev_ts) / self.speed if self.speed > 0 else 0.01
                        self._halt.wait(min(max(delay, 0.0), 5.0))
                    prev_ts = ts
                    self.sink.frame(ts, nr, vals)
                    count += 1
        if count == 0:
            raise AirViewError("Soubor neobsahuje žádné snímky (FRAME).")
        self.sink.status(f"Přehrávání dokončeno ({count} snímků)")
