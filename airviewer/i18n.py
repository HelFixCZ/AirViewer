"""Překlady uživatelského rozhraní.

Texty jsou v kódu anglicky (výchozí jazyk) a obalené funkcí `tr()`; tady je jejich český
překlad. Modul nesmí záviset na Qt – používá ho i protocol.py v pracovním vlákně.
"""
from __future__ import annotations

import re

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


def trn(text: str, count: int, /, **kw) -> str:
    """Jako `tr()`, ale s tvarem podle počtu `count` (1 snímek / 2 snímky / 5 snímků).

    `text` je anglický tvar pro víc kusů, ostatní tvary jsou v PLURALS; počet bývá
    v poli {n} (v textu může být naformátovaný – fmt_num)."""
    return _plural(text, count).format(**kw)


def _plural(text: str, count, lang: str | None = None) -> str:
    one, cs1, cs2, cs5 = PLURALS[text]
    if (lang or _lang) == "cs":
        return cs1 if count == 1 else cs2 if count in (2, 3, 4) else cs5
    return one if count == 1 else text


def _parse_count(value: str, lang: str):
    """Počet z textu (5,470 / 5 470) v jazyce `lang`; None = není celé číslo."""
    num = value.replace(",", "") if lang == "en" else value.replace(NBSP, "").replace(" ", "")
    return int(num) if num.isdigit() else None


_FIELD = re.compile(r"\{(\w+)(?:![rsa])?(?::[^{}]*)?\}")
_PATTERNS: list | None = None
_NUM = {   # čísla z fmt_num (a desetinná z formátu :g / :.1f) v jazyce, ze kterého se překládá
    "en": re.compile(r"-?\d{1,3}(?:,\d{3}){1,3}(?:\.\d{1,3})?|-?\d{1,6}\.\d{1,3}"),
    "cs": re.compile(r"-?\d{1,3}(?:" + NBSP + r"\d{3}){1,3}(?:,\d{1,3})?|-?\d{1,6},\d{1,3}"),
}
# zástupná pole, ve kterých bývá číslo (ne název, adresa, cesta ani text chyby)
_NUMERIC_FIELDS = {"a", "b", "lo", "hi", "dlo", "dhi", "n", "t", "s", "f", "mhz", "occ", "avg", "cur",
                   "mx", "lvl", "med", "p90", "p", "nr", "m", "max", "min", "dt", "empty", "iv", "lost",
                   "new", "stalls", "nodata", "res", "sig", "w", "total"}


def _renumber(value: str) -> str:
    """Číslo zapsané v druhém jazyce (5,470 / 5 470 / 2.5 / 2,5) převede do aktuálního."""
    src = "en" if _lang == "cs" else "cs"
    unit = re.fullmatch(r"(.+?)( (?:s|min|h))", value)          # doba z fmt_duration („1.7 h“)
    if unit:
        return _renumber(unit.group(1)) + unit.group(2)
    if not _NUM[src].fullmatch(value):
        return value
    num = value.replace(",", "") if src == "en" else value.replace(NBSP, "").replace(",", ".")
    dec = len(num.split(".", 1)[1]) if "." in num else 0
    return fmt_num(float(num), dec)


def _pattern(template: str):
    """Regulární výraz, kterým se pozná text vytvořený z `template` (None = nelze / příliš obecné)."""
    if "{{" in template or "}}" in template:
        return None
    parts, pos, names = [], 0, set()
    for m in _FIELD.finditer(template):
        parts.append(re.escape(template[pos:m.start()]))
        name = m.group(1)
        if name in names:
            parts.append(f"(?P={name})")
        elif name == "n":                          # počet: jen číslo (cesta před ním může mít „ (“)
            parts.append(r"(?P<n>-?\d[\d,.\xa0 ]*)")
        else:
            parts.append(f"(?P<{name}>.+?)")
        names.add(name)
        pos = m.end()
    literal = _FIELD.sub("", template)
    if "{" in literal or "}" in literal or len(literal.strip()) < 3:
        return None
    parts.append(re.escape(template[pos:]))
    return re.compile("".join(parts), re.DOTALL)


def retranslate(text: str, _depth: int = 0) -> str:
    """Text, který vytvořil `tr()` v jiném jazyce, převede do aktuálního jazyka.

    Při změně jazyka převezme nové okno texty od běžícího zdroje (stav, zařízení) – ty vznikly
    ve starém jazyce. Pozná se šablona (anglická i česká) a vložené hodnoty se dosadí do šablony
    aktuálního jazyka; neznámý text se vrátí beze změny."""
    global _PATTERNS
    if not text:
        return text
    if _PATTERNS is None:
        _PATTERNS = []
        sources = [(en, ((en, "en"), (cs, "cs")), en == cs, False) for en, cs in CS.items()]
        sources += [(en, ((en, "en"), (one, "en"), (cs1, "cs"), (cs2, "cs"), (cs5, "cs")), False, True)
                    for en, (one, cs1, cs2, cs5) in PLURALS.items()]
        for en, forms, same, plural in sources:
            for src, lang in forms:
                # víceřádkové šablony (chyby) se ukazují i jen prvním řádkem („Chyba: …“)
                for first, part in ((False, src), (True, src.split("\n", 1)[0])):
                    if first and part == src:
                        continue
                    rx = _pattern(part)
                    if rx is not None:
                        _PATTERNS.append((len(_FIELD.sub("", part)), rx, en, first, lang, same, plural))
        _PATTERNS.sort(key=lambda p: -p[0])           # nejdelší pevný text první (nejpřesnější)
    for _, rx, en, first, lang, same, plural in _PATTERNS:
        m = rx.fullmatch(text)
        if m is None:
            continue
        if plural:
            count = _parse_count(m.group("n"), lang) if "n" in m.groupdict() else None
            target = _plural(en, 5 if count is None else count)
        else:
            target = CS.get(en, en) if _lang == "cs" else en
        if first:
            target = target.split("\n", 1)[0]
        values = m.groupdict()
        if _depth < 2:
            values = {k: retranslate(v, _depth + 1) for k, v in values.items()}
            if lang != _lang or same:                 # čísla v textu jsou v druhém jazyce
                values = {k: _renumber(v) if k in _NUMERIC_FIELDS else v for k, v in values.items()}
        return _FIELD.sub(lambda f: values.get(f.group(1), f.group(0)), target)
    return text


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
    "&Play recording…": "Pře&hrát záznam…",
    "Open debug &log folder": "Otevřít složku s &ladicími logy",
    "&Save image…": "&Uložit obrázek…",
    "E&xit": "&Konec",
    "&View": "&Zobrazení",
    "&Reset zoom": "&Obnovit přiblížení",
    "&Clear data": "&Vymazat data",
    "Communication &log…": "&Log komunikace…",
    "Lan&guage": "&Jazyk",
    "&Help": "&Nápověda",
    "&Controls": "&Ovládání",
    "&About": "O &aplikaci",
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
    "channel {ch} ±10 MHz: busy {occ} %, average {avg} dBm, max {mx} dBm":
        "kanál {ch} ±10 MHz: vytížení {occ} %, průměr {avg} dBm, max {mx} dBm",
    "● Record": "● Nahrávat",
    "■ Stop": "■ Zastavit",
    "{path} is being recorded or played right now – choose another file name.":
        "Do {path} se právě nahrává nebo se přehrává – zvol jiný název souboru.",
    "Outside the licence-free bands (2400–2483.5, 5150–5350 and 5470–5875 MHz).":
        "Mimo bezlicenční pásma (2400–2483,5, 5150–5350 a 5470–5875 MHz).",
    "Range {lo:g}–{hi:g} MHz is outside this device ({dlo:g}–{dhi:g} MHz) – scanning the full device range":
        "Rozsah {lo:g}–{hi:g} MHz je mimo toto zařízení ({dlo:g}–{dhi:g} MHz) – skenuji celý rozsah zařízení",
    "Range {lo:g}–{hi:g} MHz limited to {a:g}–{b:g} MHz (device range)":
        "Rozsah {lo:g}–{hi:g} MHz omezen na {a:g}–{b:g} MHz (rozsah zařízení)",
    "The last line of the recording is incomplete – skipped":
        "Poslední řádek záznamu je neúplný – přeskočen",
    "The recording ends with a range change without data – skipped":
        "Záznam končí změnou rozsahu bez dat – ta se přeskočí",
    "The only frame of the recording has no line end – it may be incomplete":
        "Jediný snímek záznamu nemá konec řádku – nemusí být celý",
    "The device is not responding – the new range is set on a new connection":
        "Zařízení neodpovídá – nový rozsah se nastaví na novém spojení",
    "The debug log could not be written ({exc}) – it is switched off for this connection":
        "Do ladicího logu nelze zapisovat ({exc}) – pro toto připojení je vypnutý",
    "Start / stop recording the incoming data to a .dat file (F9)":
        "Spustí / zastaví nahrávání příchozích dat do souboru .dat (F9)",
    "S&tart recording": "Spustit &nahrávání",
    "S&top recording": "Zastavit &nahrávání",
    "Sa&ve collected data as recording…": "Uložit nasbí&raná data jako záznam…",
    "Save collected data as recording": "Uložit nasbíraná data jako záznam",
    "airView recordings (*.dat)": "Záznamy airView (*.dat)",
    "Connect to a device (or start the demo) first – recording saves the incoming data.":
        "Nejdřív se připoj k zařízení (nebo spusť demo) – nahrávají se příchozí data.",
    "INTERNAL ERROR – please report it together with this log:\n{text}":
        "VNITŘNÍ CHYBA – nahlas ji prosím i s tímto logem:\n{text}",
    "An internal error occurred. AirViewer keeps running, but part of the window may not have been "
    "updated.\nDetails are in the communication log (View → Communication log).":
        "Došlo k vnitřní chybě. AirViewer běží dál, ale část okna se možná neaktualizovala.\n"
        "Podrobnosti jsou v logu komunikace (Zobrazení → Log komunikace).",
    "expected FROM-TO in MHz, e.g. 5150-5875": "očekává se OD-DO v MHz, např. 5150-5875",
    "recording to play back (the same as --replay; also when a .dat file is dropped onto AirViewer.exe)":
        "záznam k přehrání (totéž jako --replay; také když se soubor .dat přetáhne na AirViewer.exe)",
    "FILE cannot be combined with --replay or --demo": "SOUBOR nejde kombinovat s --replay ani --demo",
    "Cannot open the recording {path}: {msg}": "Záznam {path} nelze otevřít: {msg}",
    "Recording discarded – no frames were received ({path})":
        "Záznam zahozen – nepřišel žádný snímek ({path})",
    "Recording stopped – writing to {path} failed: {exc}": "Nahrávání zastaveno – zápis do {path} selhal: {exc}",
    "No data collected yet.": "Zatím nejsou nasbíraná žádná data.",
    "The recording could not be saved: {exc}": "Záznam se nepodařilo uložit: {exc}",
    "&Best frequency finder…": "&Hledání nejlepší frekvence…",
    "Best frequency…": "Nejlepší frekvence…",
    "Finds the quietest centre frequency for a 5/10/20/40 MHz link (Ctrl+B)":
        "Najde nejklidnější střední frekvenci pro spoj 5/10/20/40 MHz (Ctrl+B)",
    "Best frequency finder – AirViewer": "Hledání nejlepší frekvence – AirViewer",
    "Signal of your link as airOS shows it (Signal / RSSI).\n"
    "Used only for the SINR and data-rate estimate.":
        "Signál tvého spoje, jak ho ukazuje airOS (Signal / RSSI).\n"
        "Slouží jen k odhadu SINR a rychlosti.",
    "1 stream (1×1)": "1 proud (1×1)",
    "2 streams (2×2 MIMO)": "2 proudy (2×2 MIMO)",
    "Channel width:": "Šířka kanálu:",
    "Link signal:": "Signál spoje:",
    "Radio:": "Rádio:",
    "Best: {f} MHz{ch}": "Nejlepší: {f} MHz{ch}",
    "Best: –": "Nejlepší: –",
    "Centre frequency (MHz)": "Střední frekvence (MHz)",
    "Interference and noise in a {w} MHz channel": "Rušení a šum v kanálu {w} MHz",
    "90 % of time below": "90 % času pod",
    "Typical (median)": "Běžně (medián)",
    "Noise": "Šum",
    "Best non-overlapping {w} MHz channels": "Nejlepší nepřekrývající se kanály {w} MHz",
    "Above noise (dB):": "Nad šumem (dB):",
    "Centre": "Střed",
    "Channel": "Kanál",
    "Interference\n90 % below": "Rušení\n90 % pod",
    "Busy": "Vytížení",
    "SINR\n90 % of time": "SINR\n90 % času",
    "Est. rate\n90 % of time": "Rychlost\n90 % času",
    "Interference plus noise in the channel stays below this level 90 % of the time.\n"
    "The list is sorted by it.":
        "Rušení a šum v kanálu jsou 90 % času pod touto úrovní.\n"
        "Podle ní je seznam seřazený.",
    "Share of time when the level in the channel is more than 10 dB above the noise floor\n"
    "(since the data was last cleared) – the same figure as in the channel strip.":
        "Podíl času, kdy je úroveň v kanálu o víc než 10 dB nad šumovým dnem\n"
        "(od posledního vymazání dat) – stejné číslo jako v pásu kanálů.",
    "Your link signal minus the interference level that is not exceeded 90 % of the time.":
        "Signál spoje mínus úroveň rušení, pod kterou zůstává 90 % času.",
    "Rough 802.11n PHY rate at that SINR (airMAX M).":
        "Hrubý odhad rychlosti 802.11n (PHY) při tomto SINR (airMAX M).",
    "Occupies": "Zabírá",
    "Peak": "Špička",
    "Typical": "Běžně",
    "90 % of time": "90 % času",
    "Interference": "Rušení",
    "Above noise": "Nad šumem",
    "Est. rate": "Rychlost",
    "Modulation": "Modulace",
    "no link": "spoj nepoběží",
    "Selected channel": "Vybraný kanál",
    "{p} % of the time": "{p} % času",
    "yes ({lo}–{hi} MHz)": "ano ({lo}–{hi} MHz)",
    "no": "ne",
    "Estimate for signal {sig} dBm, {radio}.": "Odhad pro signál {sig} dBm, {radio}.",
    "Calculating…": "Počítám…",
    "A {w} MHz channel does not fit into the scanned range.": "Kanál {w} MHz se nevejde do skenovaného rozsahu.",
    "Waiting for data…": "Čekám na data…",
    "Collecting data… {n} of {min} frames": "Sbírám data… {n} z {min} snímků",
    "Last {n} frames ({t}), centre frequencies in 5 MHz steps. Rough estimate – check that the frequency "
    "is allowed in your country.":
        "Posledních {n} snímků ({t}), střední frekvence po 5 MHz. Jen hrubý odhad – ověř, že je frekvence "
        "ve tvé zemi povolená.",
    "{f} MHz{ch}: 90 % of time below {p90} dBm, typically {med} dBm, busy {busy} %":
        "{f} MHz{ch}: 90 % času pod {p90} dBm, běžně {med} dBm, vytížení {busy} %",
    "{n} s": "{n} s",
    "{n} min": "{n} min",
    "{n} h": "{n} h",
    "Quietest channel: –": "Nejklidnější kanál: –",
    "Quietest channel: {ch} ({mhz} MHz, busy {occ} %)": "Nejklidnější kanál: {ch} ({mhz} MHz, vytížení {occ} %)",
    "Channel with the smallest share of time when the level within ±10 MHz of its centre\n"
    "is more than 10 dB above the noise floor (ties: lower average level).\n"
    "Preferred are channels inside the licence-free bands whose whole ±10 MHz window is scanned.\n"
    "Marked with a white frame in the channel strip of the Real-time View.":
        "Kanál, kde je úroveň v okně ±10 MHz kolem středu nejkratší dobu víc než 10 dB nad šumem\n"
        "(při shodě rozhoduje nižší průměrná úroveň).\n"
        "Přednost mají kanály v bezlicenčních pásmech, jejichž celé okno ±10 MHz je naskenované.\n"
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
    "Ctrl+N / F5 / Ctrl+D – connect / reconnect with the same settings / disconnect\n"
    "Ctrl+R – clear collected data\n"
    "Ctrl+S – save image (PNG)\n"
    "Ctrl+O – play back a recording\n"
    "F9 – start / stop recording\n"
    "Ctrl+Shift+S – save collected data as a recording\n"
    "Ctrl+B – best frequency finder\n"
    "Ctrl+L – device communication log":
        "Kolečko myši – přiblížení frekvenční osy (všechny grafy najednou)\n"
        "Tažení myší – posun po frekvenci\n"
        "Dvojklik / Ctrl+0 – zobrazit celý rozsah\n"
        "Klik na legendu Real-time View – skrýt/zobrazit křivku\n"
        "Ctrl+N / F5 / Ctrl+D – připojit / připojit znovu se stejným nastavením / odpojit\n"
        "Ctrl+R – vymazat nasbíraná data\n"
        "Ctrl+S – uložit obrázek (PNG)\n"
        "Ctrl+O – přehrát záznam\n"
        "F9 – spustit / zastavit nahrávání\n"
        "Ctrl+Shift+S – uložit nasbíraná data jako záznam\n"
        "Ctrl+B – hledání nejlepší frekvence\n"
        "Ctrl+L – log komunikace se zařízením",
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
    "{bands}, {channels}":
        "Konfigurace: {model}, firmware {fw}, rozsah {lo}–{hi} MHz, rozlišení {res:g} kHz, "
        "{bands}, {channels}",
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
    "The device stopped sending data.\n{exc}": "Zařízení přestalo posílat data.\n{exc}",
    "{exc} – opening a new connection ({n}/{max})": "{exc} – navazuji nové spojení ({n}/{max})",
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
}


# Tvary podle počtu (viz trn): anglický tvar pro víc kusů → (anglicky 1, česky 1, česky 2–4, česky 0 a 5+)
PLURALS: dict[str, tuple[str, str, str, str]] = {
    "● REC {t} · {n} frames": ("● REC {t} · {n} frame",
                               "● REC {t} · {n} snímek", "● REC {t} · {n} snímky", "● REC {t} · {n} snímků"),
    "Recording saved: {path} ({n} frames)": (
        "Recording saved: {path} ({n} frame)",
        "Záznam uložen: {path} ({n} snímek)", "Záznam uložen: {path} ({n} snímky)",
        "Záznam uložen: {path} ({n} snímků)"),
    "Saved {n} frames ({t}) to {path}": (
        "Saved {n} frame ({t}) to {path}",
        "Uložen {n} snímek ({t}) do {path}", "Uloženy {n} snímky ({t}) do {path}",
        "Uloženo {n} snímků ({t}) do {path}"),
    "Playback finished ({n} frames)": (
        "Playback finished ({n} frame)",
        "Přehrávání dokončeno ({n} snímek)", "Přehrávání dokončeno ({n} snímky)",
        "Přehrávání dokončeno ({n} snímků)"),
    "{lvl} dBm: {n} hits": ("{lvl} dBm: {n} hit", "{lvl} dBm: {n} zásah", "{lvl} dBm: {n} zásahy",
                            "{lvl} dBm: {n} zásahů"),
    "Frame {nr} has {n} values instead of {m} (damaged line?) – skipped": (
        "Frame {nr} has {n} value instead of {m} (damaged line?) – skipped",
        "Snímek {nr} má {n} hodnotu místo {m} (poškozený řádek?) – přeskočen",
        "Snímek {nr} má {n} hodnoty místo {m} (poškozený řádek?) – přeskočen",
        "Snímek {nr} má {n} hodnot místo {m} (poškozený řádek?) – přeskočen"),
    "The device did not answer {n} requests in a row ({s:.0f} s).": (
        "The device did not answer {n} request in a row ({s:.0f} s).",
        "Zařízení neodpovědělo na {n} dotaz po sobě ({s:.0f} s).",
        "Zařízení neodpovědělo na {n} dotazy po sobě ({s:.0f} s).",
        "Zařízení neodpovědělo na {n} dotazů po sobě ({s:.0f} s)."),
    "The device responds again (after {n} unanswered requests)": (
        "The device responds again (after {n} unanswered request)",
        "Zařízení znovu odpovídá (po {n} nezodpovězeném dotazu)",
        "Zařízení znovu odpovídá (po {n} nezodpovězených dotazech)",
        "Zařízení znovu odpovídá (po {n} nezodpovězených dotazech)"),
    "{n} bands": ("{n} band", "{n} pásmo", "{n} pásma", "{n} pásem"),
    "{n} channels": ("{n} channel", "{n} kanál", "{n} kanály", "{n} kanálů"),
}
