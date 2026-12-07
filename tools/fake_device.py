"""
Simulátor zařízení airMAX pro testování AirVieweru bez hardwaru.

  python tools/fake_device.py --http-port 8080 --airview-port 18888

Web: GET/POST /login.cgi (ubnt/ubnt), /status.cgi, POST /airview.cgi start=1
TCP: airView server se spustí až 3 s po /airview.cgi (jako skutečné zařízení).

Napodobení chyb skutečného zařízení (viz /sbin/airview a spectralserver z firmwaru):
  --idle-exit S   hlídač nečinnosti: bez požadavku S s → server skončí (zařízení „zpět do AP“)
  --teardown T    po skončení T s trvá návrat do AP – airview.cgi start=1 se mezitím ignoruje
  --hang-empty N  po N dotazech „GET FRAME: “ bez čísla přestane na spojení odpovídat
  --lose-every N  na každý N-tý GET FRAME neodpoví (ztracený požadavek)
  --hang-after N  po N dotazech GET FRAME přestane na spojení odpovídat (jen první spojení)
  --hang-prob P   každý GET FRAME s pravděpodobností P spojení zasekne (jako Rocket M5)

Jako skutečné zařízení: snímky vznikají průběžně (globální číslování), a když klient
v „GET FRAME: <n>“ pošle číslo aktuálního snímku, odpoví „FRAME: <n>,“ bez hodnot.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import secrets
import socketserver
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from airviewer.protocol import SpectrumSimulator  # noqa: E402

USER, PASSWORD = "ubnt", "ubnt"
SESSIONS: set[str] = set()
AV_LOCK = threading.Lock()
AV_SERVER: socketserver.ThreadingTCPServer | None = None
AV_STARTING = False
AV_CLIENTS: set = set()
LAST_REQ = 0.0
TEARDOWN_UNTIL = 0.0
HUNG_ONCE: list = []
FRAME_BASE = 0
ARGS = None

LOGIN_PAGE = """<html><body><form action="/login.cgi" method="post" enctype="multipart/form-data">
<input type="hidden" name="uri" value="/index.cgi"><input name="username">
<input type="password" name="password">%s</form></body></html>"""


class Web(BaseHTTPRequestHandler):
    def log_message(self, fmt, *a):
        print("[web]", fmt % a, flush=True)

    def _sid(self):
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "AIROS_SESSIONID":
                return v
        return None

    def _send(self, code, body="", ctype="text/html", headers=None):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, where):
        self._send(302, "", headers={"Location": where})

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        logged = self._sid() in SESSIONS
        if path == "/login.cgi":
            sid = secrets.token_hex(16)
            self._send(200, LOGIN_PAGE % "", headers={"Set-Cookie": f"AIROS_SESSIONID={sid}; Path=/"})
        elif not logged:
            self._redirect("/login.cgi")
        elif path == "/index.cgi":
            self._send(200, "<html><body>airOS main page</body></html>")
        elif path == "/status.cgi":
            self._send(200, json.dumps({
                "host": {"hostname": "fake-ap", "devmodel": "Rocket M5 Titanium", "fwversion": "XW.v6.3.0"},
                "wireless": {"frequency": "5600 MHz"},
                "interfaces": [{"ifname": "eth0", "hwaddr": "DC:9F:DB:66:D1:43"},
                               {"ifname": "wifi0", "hwaddr": "DC:9F:DB:66:D1:44"}],
            }), "application/json")
        elif path == "/airview.cgi":
            self._send(200, "<html>airView</html>")
        else:
            self._send(404, "not found")

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        if path == "/login.cgi":
            sid = self._sid()
            if "multipart" in self.headers.get("Content-Type", ""):
                fields = {}
                for chunk in body.split("Content-Disposition: form-data; name=\"")[1:]:
                    name, _, rest = chunk.partition("\"")
                    fields[name] = rest.strip().split("\r\n")[0]
            else:
                fields = {k: v[0] for k, v in urllib.parse.parse_qs(body).items()}
            if sid and fields.get("username") == USER and fields.get("password") == PASSWORD:
                SESSIONS.add(sid)
                self._redirect("/index.cgi")
            else:
                self._send(200, LOGIN_PAGE % "<b>Invalid credentials.</b>")
        elif path == "/airview.cgi":
            if self._sid() not in SESSIONS:
                self._redirect("/login.cgi")
                return
            global AV_STARTING
            with AV_LOCK:
                busy = AV_SERVER is not None or AV_STARTING or time.time() < TEARDOWN_UNTIL
                if not busy:
                    AV_STARTING = True
            if busy:
                print("[web] airView start requested – already running / shutting down, ignored", flush=True)
            else:
                print("[web] airView start requested", flush=True)
                threading.Timer(ARGS.start_delay, start_airview_server).start()
            self._send(200, "<html>airView started</html>")
        else:
            self._send(404, "not found")


RES = 312500
MIN_HZ, MAX_HZ = 4920_000_000, 6100_000_000


def configuration_line() -> str:
    """Stejná struktura jako odpověď skutečného Rocket M5 (XM.v6.3.11)."""
    bands = [(5725, 5825, "5.725-5.825 (U-NII Upper Band)"), (5150, 5250, "5.150-5.250 (U-NII Lower Band)"),
             (5250, 5350, "5.250-5.350 (U-NII Middle Band)"), (5470, 5725, "5.470-5.725 (U-NII Worldwide)"),
             (4920, 5000, "4.920-5.000")] + [(f, f + 100, f"{f / 1000:.3f}-{(f + 100) / 1000:.3f}")
                                              for f in range(5000, 6100, 100)]
    band_s = "~".join(f"{a * 1000000}|{b * 1000000}|{t}" for a, b, t in bands)
    chans = "~".join(f"{(f - 5000) // 5 + (200 if f <= 5000 else 0)}|{f * 1000000}|20000000"
                     for f in range(4920, 6101, 5))
    mac = "AABBCC001122"
    return (f"CONFIGURATION: 2,XM.v6.3.11,Tue Apr 25 17:46:04 EEST 2023,0xe1b5,Rocket M5,Rocket M5,{mac},R5N,"
            f"{mac},0,0xe1b5,XM.v6.3.11,Tue Apr 25 17:46:04 EEST 2023,{band_s},{RES},{chans},,1,dbm,"
            f"dBm - detected power per carrier,1,-150,4920,6100")


class AirViewHandler(socketserver.StreamRequestHandler):
    def handle(self):
        print("[av] client connected", self.client_address, flush=True)
        with AV_LOCK:
            AV_CLIENTS.add(self.request)
        try:
            self._loop()
        except OSError:
            pass
        finally:
            with AV_LOCK:
                AV_CLIENTS.discard(self.request)
        print("[av] client disconnected", flush=True)

    def _loop(self):
        global LAST_REQ
        lo, hi = MIN_HZ, MAX_HZ
        sim = None
        nr, last_t, frame, started, stall = 0, 0.0, None, 0.0, 0.0
        n_get = n_empty = 0
        hung = False
        for raw in self.rfile:
            if hung:
                continue                        # zaseknuté vlákno serveru: nic nezpracuje
            line = raw.decode("ascii", "replace").strip()
            key, _, val = line.partition(":")
            key, val = key.strip().upper(), val.strip()
            LAST_REQ = time.time()
            if key == "CONNECT":
                reply = configuration_line()
            elif key == "REQUEST RANGE":
                a, b = (float(x) for x in val.split(","))
                a, b = max(a, MIN_HZ), min(b, MAX_HZ)
                if a >= b:
                    reply = "ERROR: invalid range"
                else:
                    lo, hi = a, b
                    reply = f"SCAN RANGE: {int(lo)},{int(hi)}"
            elif key == "STOP SCAN":
                sim = None
                reply = "RESULT: 0"
            elif key == "START SCAN":
                bins = int((hi - lo) / RES)
                sim = SpectrumSimulator(lo / 1e6, hi / 1e6, bins)
                nr, frame, started = 0, None, time.time()
                # skutečné zařízení: celé pásmo trvá déle než úzký rozsah
                stall = ARGS.stall * (hi - lo) / (MAX_HZ - MIN_HZ)
                reply = "RESULT: 0"
            elif key == "GET FRAME":
                n_get += 1
                if n_get <= 3 or n_get % 50 == 0:
                    print(f"[av] GET FRAME #{n_get} arg={val!r}", flush=True)
                if not val:
                    n_empty += 1
                    if ARGS.hang_empty and n_empty >= ARGS.hang_empty:
                        print(f"[av] GET FRAME without number #{n_empty} – connection hangs", flush=True)
                        hung = True
                        continue
                if ARGS.hang_after and n_get >= ARGS.hang_after and not HUNG_ONCE:
                    HUNG_ONCE.append(1)
                    print(f"[av] GET FRAME #{n_get} – connection hangs (--hang-after)", flush=True)
                    hung = True
                    continue
                if ARGS.hang_prob and frame is not None and random.random() < ARGS.hang_prob:
                    print(f"[av] GET FRAME #{n_get} – connection hangs (--hang-prob)", flush=True)
                    hung = True
                    continue
                if ARGS.lose_every and n_get % ARGS.lose_every == 0:
                    print(f"[av] GET FRAME #{n_get} lost (no reply)", flush=True)
                    continue
                if sim is None:
                    reply = "ERROR: scan not started"
                else:
                    now = time.time()
                    if frame is None and now - started < 0.5:
                        reply = "FRAME: 0," + ",".join(["-150"] * sim.f.size)   # ještě bez dat
                    else:
                        if frame is None and now - started < stall:
                            time.sleep(stall - (now - started))                  # zablokuje odpověď
                            now = time.time()
                        if frame is None:
                            last_t = now                       # čas prvního snímku s daty
                        cur = FRAME_BASE + 1 + int((now - last_t) * ARGS.fps)
                        if frame is None or cur != nr:
                            frame, nr = sim.next(), cur        # snímky běží i bez dotazů
                        if val == str(nr):
                            reply = f"FRAME: {nr},"            # klient už snímek má
                        else:
                            reply = "FRAME: " + ",".join([str(nr)] + [str(int(v)) for v in frame])
            else:
                reply = "ERROR: unknown command"
            if key != "GET FRAME":
                print(f"[av] {line!r} -> {reply[:60]!r}", flush=True)
            self.wfile.write((reply + "\n").encode("ascii"))


def start_airview_server():
    global AV_SERVER, AV_STARTING, LAST_REQ
    with AV_LOCK:
        AV_STARTING = False
        if AV_SERVER:
            return
        socketserver.ThreadingTCPServer.allow_reuse_address = True
        AV_SERVER = socketserver.ThreadingTCPServer(("127.0.0.1", ARGS.airview_port), AirViewHandler)
        AV_SERVER.daemon_threads = True
        LAST_REQ = time.time()
        threading.Thread(target=AV_SERVER.serve_forever, daemon=True).start()
        print(f"[av] listening on {ARGS.airview_port}", flush=True)


def watchdog():
    """Hlídač nečinnosti jako spectralserver: bez požadavků → konec, „zpět do AP“."""
    global AV_SERVER, TEARDOWN_UNTIL
    while True:
        time.sleep(0.25)
        with AV_LOCK:
            srv = AV_SERVER
            idle = time.time() - LAST_REQ
            if srv is None or not ARGS.idle_exit or idle < ARGS.idle_exit:
                continue
            AV_SERVER = None
            TEARDOWN_UNTIL = time.time() + ARGS.teardown
            clients = list(AV_CLIENTS)
        print(f"[av] idle for {idle:.0f} s – exiting, back to AP (teardown {ARGS.teardown:g} s)", flush=True)
        srv.shutdown()
        srv.server_close()
        for c in clients:
            try:
                c.shutdown(2)
                c.close()
            except OSError:
                pass


def main():
    global ARGS
    ap = argparse.ArgumentParser()
    ap.add_argument("--http-port", type=int, default=8080)
    ap.add_argument("--airview-port", type=int, default=18888)
    ap.add_argument("--fps", type=float, default=3.0)
    ap.add_argument("--start-delay", type=float, default=3.0,
                    help="za kolik s po /airview.cgi začne airView server přijímat spojení")
    ap.add_argument("--stall", type=float, default=20.0,
                    help="kolik s trvá první snímek pro celé pásmo (užší rozsah úměrně méně)")
    ap.add_argument("--idle-exit", type=float, default=0.0,
                    help="bez požadavku tolik s → airView server skončí (0 = nikdy)")
    ap.add_argument("--teardown", type=float, default=5.0,
                    help="po skončení tolik s trvá návrat do AP (airview.cgi se ignoruje)")
    ap.add_argument("--hang-empty", type=int, default=0,
                    help="po tolika „GET FRAME: “ bez čísla spojení přestane odpovídat (0 = nikdy)")
    ap.add_argument("--hang-after", type=int, default=0,
                    help="po tolika GET FRAME první spojení přestane odpovídat (0 = nikdy)")
    ap.add_argument("--hang-prob", type=float, default=0.0,
                    help="pravděpodobnost, že GET FRAME spojení zasekne (0 = nikdy)")
    ap.add_argument("--lose-every", type=int, default=0,
                    help="na každý N-tý GET FRAME neodpoví (0 = vždy odpoví)")
    ARGS = ap.parse_args()
    threading.Thread(target=watchdog, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", ARGS.http_port), Web)
    print(f"[web] listening on {ARGS.http_port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
