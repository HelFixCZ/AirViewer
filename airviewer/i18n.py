"""Překlady uživatelského rozhraní.

Texty jsou v kódu anglicky (výchozí jazyk) a obalené funkcí `tr()`; tady je jejich český
překlad. Modul nesmí záviset na Qt – používá ho i protocol.py v pracovním vlákně.
"""
from __future__ import annotations

LANGUAGES = {"en": "English", "cs": "Čeština"}   # kód → název v daném jazyce
DEFAULT_LANGUAGE = "en"
NBSP = chr(0xA0)                                 # oddělovač tisíců v češtině

_lang = DEFAULT_LANGUAGE


def set_language(code: str | None) -> str:
    global _lang
    _lang = code if code in LANGUAGES else DEFAULT_LANGUAGE
    return _lang


def language() -> str:
    return _lang


def tr(text: str, /, **kw) -> str:
    """Přeloží `text` do aktuálního jazyka; s argumenty jako `str.format(**kw)`."""
    if _lang == "cs":
        text = CS.get(text, text)
    return text.format(**kw) if kw else text


def fmt_num(value: float, dec: int = 0) -> str:
    """Číslo s oddělovači tisíců: 5,150.5 (en) / 5 150,5 (cs, nezlomitelná mezera)."""
    text = f"{value:,.{dec}f}"
    if _lang == "cs":
        text = text.replace(",", NBSP).replace(".", ",")
    return text


CS: dict[str, str] = {
    # ---------------------------------------------------------------- app.py
    "Click to hide / show the trace": "Kliknutím křivku skryješ / zobrazíš",
    "1× (real time)": "1× (reálný čas)",
    "As fast as possible": "Co nejrychleji",
    "Play recording": "Přehrát záznam",
    "airView recordings (*.dat *.txt *.log);;All files (*)":
        "Záznamy airView (*.dat *.txt *.log);;Všechny soubory (*)",
    "Playback speed": "Rychlost přehrávání",
    "Speed:": "Rychlost:",
    "Connect to device – AirViewer": "Připojení k zařízení – AirViewer",
    "Connect to a Ubiquiti airMAX device": "Připojení k zařízení Ubiquiti airMAX",
    "Language:": "Jazyk:",
    "e.g. 192.168.1.20": "např. 192.168.1.20",
    "Remember password": "Zapamatovat heslo",
    "The password is stored unencrypted in the Windows registry (HKCU\\Software\\AirViewer).":
        "Heslo se uloží nešifrovaně do registru Windows (HKCU\\Software\\AirViewer).",
    "From": "Od",
    "To": "Do",
    "Device address:": "Adresa zařízení:",
    "User:": "Uživatel:",
    "Password:": "Heslo:",
    "Frequency range:": "Frekvenční rozsah:",
    "The narrower the range, the faster the charts update. The range can also be changed while running.":
        "Čím menší rozsah, tím rychleji se grafy obnovují. Rozsah lze měnit i za běhu.",
    "Advanced settings": "Rozšířené nastavení",
    "Automatic (HTTPS, then HTTP)": "Automaticky (HTTPS, pak HTTP)",
    "default": "výchozí",
    "After switching to airView, the device is often unreachable for a while. "
    "The device itself waits for a client for about 90 s, then returns to normal mode.":
        "Po přepnutí do airView bývá zařízení chvíli nedostupné. "
        "Zařízení samo čeká na klienta asi 90 s, pak se vrátí do běžného režimu.",
    "airView is already running on the device – don't log in via web":
        "airView už na zařízení běží – nepřihlašovat se přes web",
    "Record data to folder:": "Nahrávat data do složky:",
    "Web interface:": "Webové rozhraní:",
    "airView port:": "Port airView:",
    "Wait for airView to start:": "Čekat na start airView:",
    "Save debug log – everything the device sends (Documents\\AirViewer\\logs)":
        "Ukládat ladicí log – vše, co zařízení pošle (Dokumenty\\AirViewer\\logs)",
    "One file per connection. Useful for analysis when something doesn't work.":
        "Každé připojení = jeden soubor. Hodí se pro analýzu, když něco nefunguje.",
    "While scanning, the device interrupts wireless traffic (clients are disconnected). "
    "After AirViewer disconnects, the device usually returns to normal operation within ~10 s.":
        "Během skenování zařízení přeruší bezdrátový provoz (klienti se odpojí). "
        "Po odpojení AirVieweru se zařízení obvykle do ~10 s vrátí do běžného provozu.",
    "Simulated data without a device": "Simulovaná data bez zařízení",
    "Play recording…": "Přehrát záznam…",
    "About…": "O aplikaci…",
    "Cancel": "Zrušit",
    "Connect": "Připojit",
    "The range is read from the device (min. – max.)": "Rozsah se zjistí ze zařízení (min. – max.)",
    "Recordings folder": "Složka pro záznamy",
    "Enter the IP address or name of the device.": "Zadej IP adresu nebo jméno zařízení.",
    "The end of the range must be greater than the start.": "Konec rozsahu musí být větší než začátek.",
    "Communication log – AirViewer": "Log komunikace – AirViewer",
    "Copy all": "Kopírovat vše",
    "Clear": "Vymazat",
    "Close": "Zavřít",
    "AirViewer – airView spectrum analyzer": "AirViewer – spektrální analyzátor airView",
    "Device: not connected": "Zařízení: nepřipojeno",
    "Frames: {n}": "Snímků: {n}",
    "Range from": "Rozsah od",
    "to": "do",
    "Apply": "Použít",
    "Switches scanning to the entered range (Enter in the range field)":
        "Přepne skenování na zadaný rozsah (Enter v poli rozsahu)",
    "Presets": "Předvolby",
    "Clear data": "Vymazat data",
    "Clears the waterfall, histogram, average and maximum": "Vynuluje waterfall, histogram, průměr i maximum",
    "Elapsed time (min)": "Uplynulý čas (min)",
    "Level (dBm)": "Úroveň (dBm)",
    "Power (dBm):": "Výkon (dBm):",
    "Hit count:": "Počet zásahů:",
    "Current": "Aktuální",
    "Average": "Průměr",
    "Channels": "Kanály",
    "Not connected": "Nepřipojeno",
    "&File": "&Soubor",
    "&Connect…": "&Připojit…",
    "&Reconnect": "Připojit &znovu",
    "&Disconnect": "&Odpojit",
    "D&emo (simulated data)": "&Demo (simulovaná data)",
    "&Play recording…": "Přehrát &záznam…",
    "Open debug &log folder": "Otevřít složku s &ladicími logy",
    "&Save image…": "&Uložit obrázek…",
    "E&xit": "&Konec",
    "&View": "&Zobrazení",
    "&Reset zoom": "&Obnovit přiblížení",
    "&Clear data": "&Vymazat data",
    "Communication &log…": "&Log komunikace…",
    "&Language": "&Jazyk",
    "&Help": "&Nápověda",
    "&Controls": "&Ovládání",
    "&About": "&O aplikaci",
    "Device: …": "Zařízení: …",
    "Cannot create a file in folder {folder}: {exc}": "Soubor ve složce {folder} nelze vytvořit: {exc}",
    "=== Connecting to {host} ===": "=== Připojuji k {host} ===",
    "Debug log (everything from the device): {path}": "Ladicí log (vše od zařízení): {path}",
    "=== Playing {path} ===": "=== Přehrávám {path} ===",
    "Disconnected": "Odpojeno",
    "Disconnected by user": "Odpojeno uživatelem",
    "Device: {text}": "Zařízení: {text}",
    "Scan range: {lo} – {hi} MHz": "Rozsah skenování: {lo} – {hi} MHz",
    "Full device range ({lo}–{hi} MHz)": "Celý rozsah zařízení ({lo}–{hi} MHz)",
    "Changing range to {lo}–{hi} MHz…": "Měním rozsah na {lo}–{hi} MHz…",
    "Range request {lo}–{hi} MHz": "Požadavek na rozsah {lo}–{hi} MHz",
    "Error: {msg}": "Chyba: {msg}",
    "ERROR: {msg}": "CHYBA: {msg}",
    "AirViewer – error": "AirViewer – chyba",
    "Show log": "Zobrazit log",
    "Connect…": "Připojit…",
    " (channel {ch})": " (kanál {ch})",
    "current {cur} / average {avg} / max {mx} dBm": "aktuální {cur} / průměr {avg} / max {mx} dBm",
    "{lvl} dBm: {n} hits": "{lvl} dBm: {n} zásahů",
    "channel {ch} ±10 MHz: busy {occ} %, average {avg} dBm, max {mx} dBm":
        "kanál {ch} ±10 MHz: vytížení {occ} %, průměr {avg} dBm, max {mx} dBm",
    "&Best frequency finder…": "&Hledání nejlepší frekvence…",
    "Best frequency…": "Nejlepší frekvence…",
    "Finds the quietest centre frequency for a 5/10/20/40 MHz link (Ctrl+B)":
        "Najde nejklidnější střední frekvenci pro spoj 5/10/20/40 MHz (Ctrl+B)",
    "Best frequency finder – AirViewer": "Hledání nejlepší frekvence – AirViewer",
    "Signal of your link as airOS shows it (Signal / RSSI).\n"
    "Used only for the SINR and data-rate estimate.":
        "Signál vašeho spoje, jak ho ukazuje airOS (Signal / RSSI).\n"
        "Slouží jen k odhadu SINR a rychlosti.",
    "1 stream (1×1)": "1 proud (1×1)",
    "2 streams (2×2 MIMO)": "2 proudy (2×2 MIMO)",
    "Channel width:": "Šířka kanálu:",
    "Your link signal:": "Signál spoje:",
    "Radio:": "Rádio:",
    "Centre frequency (MHz)": "Střední frekvence (MHz)",
    "Interference and noise in the channel": "Rušení a šum v kanálu",
    "90 % of time below": "90 % času pod",
    "Median": "Medián",
    "Noise": "Šum",
    "Centre (MHz)": "Střed (MHz)",
    "Channel": "Kanál",
    "Busy": "Vytížení",
    "90 % below": "90 % pod",
    "Max": "Max",
    "SINR typ. / 90 %": "SINR běžně / 90 %",
    "Est. rate typ. / 90 %": "Odhad rychlosti běžně / 90 %",
    "no link": "spoj nepoběží",
    "≈ {mbps} Mbit/s (MCS {mcs}, {mod})": "≈ {mbps} Mbit/s (MCS {mcs}, {mod})",
    "{a} / {b} Mbit/s": "{a} / {b} Mbit/s",
    "Collecting data… (at least {n} frames are needed and the {w} MHz window must fit into the scanned range)":
        "Sbírám data… (je potřeba aspoň {n} snímků a okno {w} MHz se musí vejít do skenovaného rozsahu)",
    "<b>Best for {w} MHz: {f} MHz</b>{ch} – interference and noise in the channel are typically "
    "{med} dBm and stay below {p90} dBm 90 % of the time (busy {busy} %).<br>"
    "With your signal {sig} dBm: typically SINR ≈ {s1} dB, {r1}; in the worst 10 % of the time "
    "SINR ≈ {s2} dB, {r2}.":
        "<b>Nejlepší pro {w} MHz: {f} MHz</b>{ch} – rušení a šum v kanálu jsou běžně {med} dBm "
        "a 90 % času zůstávají pod {p90} dBm (vytížení {busy} %).<br>"
        "S vaším signálem {sig} dBm: běžně SINR ≈ {s1} dB, {r1}; v nejhorších 10 % času "
        "SINR ≈ {s2} dB, {r2}.",
    "Based on the last {n} frames ({t}). Centre frequencies in 5 MHz steps, whole channel inside the "
    "scanned range. Rough estimate – check that the frequency is allowed in your country "
    "(5,250–5,725 MHz needs DFS).":
        "Z posledních {n} snímků ({t}). Střední frekvence po 5 MHz, celý kanál uvnitř skenovaného "
        "rozsahu. Jen hrubý odhad – ověřte, že je frekvence ve vaší zemi povolená "
        "(5 250–5 725 MHz vyžaduje DFS).",
    "{n} s": "{n} s",
    "{n} min": "{n} min",
    "{n} h": "{n} h",
    "Quietest channel: –": "Nejklidnější kanál: –",
    "Quietest channel: {ch} ({mhz} MHz, busy {occ} %)": "Nejklidnější kanál: {ch} ({mhz} MHz, vytížení {occ} %)",
    "Channel with the smallest share of time when the level within ±10 MHz of its centre\n"
    "is more than 10 dB above the noise floor (ties: lower average level).\n"
    "Marked with a white frame in the channel strip of the Real-time View.":
        "Kanál, kde je úroveň v okně ±10 MHz kolem středu nejkratší dobu víc než 10 dB nad šumem\n"
        "(při shodě rozhoduje nižší průměrná úroveň).\n"
        "V pásu kanálů v Real-time View je označený bílým rámečkem.",
    "time {t} min": "čas {t} min",
    "cursor {lvl} dBm": "kurzor {lvl} dBm",
    "Save image": "Uložit obrázek",
    "The image could not be saved.": "Obrázek se nepodařilo uložit.",
    "Controls": "Ovládání",
    "Mouse wheel – zoom the frequency axis (all charts at once)\n"
    "Drag – pan along the frequency axis\n"
    "Double-click / Ctrl+0 – show the full range\n"
    "Click the Real-time View legend – hide/show a trace\n"
    "Ctrl+R – clear collected data\n"
    "Ctrl+L – device communication log\n"
    "F5 – reconnect with the same settings":
        "Kolečko myši – přiblížení frekvenční osy (všechny grafy najednou)\n"
        "Tažení myší – posun po frekvenci\n"
        "Dvojklik / Ctrl+0 – zobrazit celý rozsah\n"
        "Klik na legendu Real-time View – skrýt/zobrazit křivku\n"
        "Ctrl+R – vymazat nasbíraná data\n"
        "Ctrl+L – log komunikace se zařízením\n"
        "F5 – připojit znovu se stejným nastavením",
    "About": "O aplikaci",
    "<b>AirViewer {version}</b><br>"
    "Replacement for the Ubiquiti airView Java client for airMAX devices (airOS 5.x / 6.x).<br><br>"
    "Protocol based on the <i>py-ubnt-airviewer</i> project (AnyWi Technologies, BSD license).<br>"
    "Recordings (.dat) are compatible with py-ubnt-airviewer.":
        "<b>AirViewer {version}</b><br>"
        "Náhrada Java klienta Ubiquiti airView pro zařízení airMAX (airOS 5.x / 6.x).<br><br>"
        "Protokol podle projektu <i>py-ubnt-airviewer</i> (AnyWi Technologies, BSD licence).<br>"
        "Záznamy (.dat) jsou kompatibilní s py-ubnt-airviewer.",
    "UBNT airView spectrum analyzer": "Spektrální analyzátor UBNT airView",
    "run with simulated data": "spustit se simulovanými daty",
    "FILE": "SOUBOR",
    "play back a recording": "přehrát záznam",
    "playback speed (0 = max)": "rychlost přehrávání (0 = max)",
    "connect directly to the device": "připojit se rovnou k zařízení",
    "FROM-TO": "OD-DO",
    "range in MHz, e.g. 5150-5875": "rozsah v MHz, např. 5150-5875",
    "FOLDER": "SLOŽKA",
    "record data to folder": "nahrávat data do složky",
    "do not save the debug log": "neukládat ladicí log",
    "user interface language": "jazyk uživatelského rozhraní",

    # ----------------------------------------------------------- protocol.py
    "Full device range": "Celý rozsah zařízení",
    "2.4 GHz (2402–2497 MHz)": "2,4 GHz (2402–2497 MHz)",
    "Custom (from – to)": "Vlastní (od – do)",
    "{line}… ({n} chars)": "{line}… ({n} znaků)",
    "Invalid user name or password.": "Neplatné uživatelské jméno nebo heslo.",
    "Login failed – the device keeps returning the login page.":
        "Přihlášení se nezdařilo – zařízení stále vrací přihlašovací stránku.",
    "The device does not support airView (/airview.cgi not found).":
        "Zařízení nepodporuje airView (/airview.cgi nenalezeno).",
    "The device did not respond within {t:.0f} s.": "Zařízení neodpovědělo do {t:.0f} s.",
    "The device closed the connection.": "Zařízení ukončilo spojení.",
    "FRAME identical to the previous one (repeat {n}, {chars} chars)":
        "FRAME stejný jako předchozí (opakování {n}, {chars} znaků)",
    "FRAME {nr} ({n} values, log is already large – abbreviated)":
        "FRAME {nr} ({n} hodnot, log už je velký – zkráceno)",
    "AirViewer {version} – debug log, settings: {cfg}": "AirViewer {version} – ladicí log, nastavení: {cfg}",
    "Recording data to {path}": "Nahrávám data do {path}",
    "Starting airView on the device…": "Zapínám airView na zařízení…",
    "airview.cgi: start=1 sent – the device is switching the radio and may be completely "
    "unreachable for a while":
        "airview.cgi: start=1 odesláno – zařízení přepíná rádio, chvíli může být úplně nedostupné",
    "Interrupted.": "Přerušeno.",
    "Logging in to {base} …": "Přihlašuji se k {base} …",
    "Login: {base}/login.cgi (user {user})": "Přihlášení: {base}/login.cgi (uživatel {user})",
    "Login OK": "Přihlášení OK",
    "Cannot connect to the device web interface.\n{last}": "Nelze se připojit k webovému rozhraní zařízení.\n{last}",
    "read failed: {exc}": "čtení selhalo: {exc}",
    "connection to {host}:{port} failed after {t:.1f} s: {exc!r}":
        "spojení s {host}:{port} selhalo po {t:.1f} s: {exc!r}",
    "connected to {host}:{port} in {t:.2f} s (local {lhost}:{lport})":
        "spojeno s {host}:{port} za {t:.2f} s (lokálně {lhost}:{lport})",
    "The device rejected range {lo:g}–{hi:g} MHz": "Zařízení odmítlo rozsah {lo:g}–{hi:g} MHz",
    "The device refused to start scanning: {line}": "Zařízení odmítlo spustit skenování: {line}",
    "Checking whether airView is already running on {host}…": "Zkouším, jestli airView na {host} už běží…",
    "airView port is open, but the connection failed: {exc}": "airView port je otevřený, ale spojení selhalo: {exc}",
    "airView was already running on the device – connected directly, without switching the radio again":
        "airView už na zařízení běžel – připojeno rovnou, bez nového přepínání rádia",
    "Diagnostics: device web interface (port {port}) responds – only waiting for the airView server":
        "Diagnostika: web zařízení (port {port}) odpovídá – čeká se jen na airView server",
    "Diagnostics: device web interface (port {port}) does NOT respond – the whole device is "
    "temporarily unreachable (switching the radio)":
        "Diagnostika: web zařízení (port {port}) NEODPOVÍDÁ – zařízení je dočasně celé nedostupné "
        "(přepíná rádio)",
    "airView server is not accepting connections – sending airview.cgi start=1 again":
        "airView server nepřijímá spojení – posílám znovu airview.cgi start=1",
    "Restarting airView failed: {exc}": "Opětovné zapnutí airView se nepovedlo: {exc}",
    "Connecting to airView server {host}:{port} …": "Připojuji se k airView serveru {host}:{port} …",
    "airView not responding yet ({t:.0f} s): {exc}": "airView zatím neodpovídá ({t:.0f} s): {exc}",
    "airView server {host}:{port} still not responding after {t:.0f} s.\n{exc}\n\n"
    "The device is often completely unreachable for a while when switching the radio. If the "
    "device web interface shows \"Wireless Mode: Spectrum Analyzer\", try File → Reconnect (F5) – "
    "AirViewer will connect directly. Alternatively, increase \"Wait for airView to start\" "
    "in the advanced settings.":
        "airView server {host}:{port} neodpovídá ani po {t:.0f} s.\n{exc}\n\n"
        "Zařízení bývá při přepínání rádia chvíli úplně nedostupné. Pokud je ve webu "
        "zařízení „Wireless Mode: Spectrum Analyzer“, zkus Soubor → Připojit znovu (F5) – "
        "AirViewer se připojí rovnou. Případně prodluž „Čekat na start airView“ "
        "v rozšířeném nastavení.",
    "Waiting for the device to start airView… {t:.0f} / {total:.0f} s":
        "Čekám, až zařízení spustí airView… {t:.0f} / {total:.0f} s",
    "Configuration: {model}, firmware {fw}, range {lo}–{hi} MHz, resolution {res:g} kHz, "
    "{bands} bands, {channels} channels":
        "Konfigurace: {model}, firmware {fw}, rozsah {lo}–{hi} MHz, rozlišení {res:g} kHz, "
        "{bands} pásem, {channels} kanálů",
    "The device refused the connection: {line}": "Zařízení odmítlo spojení: {line}",
    "The device rejected the requested frequency range ({lo:g}–{hi:g} MHz).":
        "Zařízení odmítlo požadovaný frekvenční rozsah ({lo:g}–{hi:g} MHz).",
    "STOP SCAN: unexpected reply {line}": "STOP SCAN: neočekávaná odpověď {line}",
    "Changing the range on the existing connection failed ({exc}), reconnecting":
        "Změna rozsahu na stávajícím spojení selhala ({exc}), připojuji znovu",
    "Waiting for the first frame…": "Čekám na první snímek…",
    "no reply within {t:g} s ({n}× in a row, silent for {s:.1f} s) – asking again":
        "bez odpovědi do {t:g} s ({n}× po sobě, ticho {s:.1f} s) – ptám se znovu",
    "The device has not responded for {s:.0f} s – asking again…": "Zařízení neodpovídá {s:.0f} s – ptám se znovu…",
    "The device did not answer {n} requests in a row ({s:.0f} s).":
        "Zařízení neodpovědělo na {n} dotazů po sobě ({s:.0f} s).",
    "The device stopped sending data.\n{exc}": "Zařízení přestalo posílat data.\n{exc}",
    "{exc} – opening a new connection ({n}/{max})": "{exc} – navazuji nové spojení ({n}/{max})",
    "The device responds again (after {n} unanswered requests)":
        "Zařízení znovu odpovídá (po {n} nezodpovězených dotazech)",
    "Frame {nr} has no data yet (all {nodata:g}), waiting… ({n}×)":
        "Snímek {nr} zatím bez dat (samé {nodata:g}), čekám… ({n}×)",
    "Waiting for the first frame – the device is sweeping the band… {t:.0f} s":
        "Čekám na první snímek – zařízení prochází pásmo… {t:.0f} s",
    "request interval {a:.0f} → {b:.0f} ms": "interval dotazů {a:.0f} → {b:.0f} ms",
    "Frame {nr}: {n} values, {lo:g} to {hi:g} dBm, {empty} without data, +{dt:.1f} s":
        "Snímek {nr}: {n} hodnot, {lo:g} až {hi:g} dBm, {empty} bez dat, +{dt:.1f} s",
    "{new} new frames, {nr} \"nothing new\" replies, {lost} unanswered requests, "
    "{stalls}× reconnected, request interval {iv:.0f} ms":
        "{new} nových snímků, {nr} odpovědí „nic nového“, {lost} nezodpovězených dotazů, "
        "{stalls}× nové spojení, interval dotazů {iv:.0f} ms",
    "Scanning…": "Skenuji…",
    "{name} at ubnt://{host}:{port}": "{name} na ubnt://{host}:{port}",
    "DEMO – simulated data": "DEMO – simulovaná data",
    "Demo mode": "Demo režim",
    "Recording {name}": "Záznam {name}",
    "Playing recording…": "Přehrávám záznam…",
    "The recording lacks the frequency range – the X axis shows bin numbers.":
        "V záznamu chybí frekvenční rozsah – osa X ukazuje čísla binů.",
    "The file contains no frames (FRAME).": "Soubor neobsahuje žádné snímky (FRAME).",
    "Playback finished ({n} frames)": "Přehrávání dokončeno ({n} snímků)",
}
