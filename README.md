# AirViewer

Náhrada Java klienta **Ubiquiti airView** (spektrální analyzátor) pro zařízení airMAX
s airOS 5.x / 6.x (Rocket M, NanoStation M, PowerBeam M, Bullet M…).
Jeden soubor `AirViewer.exe`, bez Javy.

![zobrazení](docs/screenshot.png)

## Použití

1. Spusť `dist\AirViewer.exe`.
2. Zadej IP adresu zařízení, uživatele a heslo → **Připojit**.
3. Aplikace se přihlásí do webu zařízení, zapne airView a začne kreslit:
   - **Waterfall View** – výkon v čase (nahoře nejnovější),
   - **Waveform View** – histogram, jak často se která úroveň na frekvenci objevila,
   - **Real-time View** – aktuální / průměr / maximum + průměr po 20MHz kanálech.

Během skenování zařízení **přeruší bezdrátový provoz** (stejně jako originál),
takže se připojuj po kabelu nebo z LAN strany.

Ovládání: kolečko = zoom frekvence (všechny grafy), tažení = posun, dvojklik / `Ctrl+0` = celý rozsah,
klik na legendu = skrýt křivku, `Ctrl+R` = vymazat data, `Ctrl+L` = log komunikace, `F5` = připojit znovu.

### Frekvenční rozsah
- V přihlašovacím dialogu: *Celý rozsah zařízení*, předvolba, nebo **Od / Do** v MHz.
- Za běhu v horní liště: **Rozsah od … do …** → *Použít* (nebo Enter), případně **Předvolby**
  se seznamem pásem, který pošle samo zařízení (U-NII-1/2/2e/3, 100MHz úseky…).
- Celé pásmo (4920–6100 MHz, 3776 bodů po 312,5 kHz) zařízení prochází pomalu – první snímek
  může trvat desítky sekund. Užší rozsah = rychlejší obnovování.

### Ladicí log
Každé připojení se ukládá do `Dokumenty\AirViewer\logs\airviewer-<IP>-<datum>.log`
(*Soubor → Otevřít složku s ladicími logy*). Obsahuje vše s časem v ms: HTTP kroky (bez hesla),
TCP spojení, každý příkaz a odpověď zařízení včetně celých snímků; opakovaný stejný snímek jen zkráceně.
Nad 200 MB se snímky dál zapisují jen souhrnně. Vypnout: Rozšířené nastavení → *Ukládat ladicí log*.

### Start airView
Po `airview.cgi` zařízení přepne rádio a bývá i desítky sekund úplně nedostupné.
AirViewer čeká až 90 s (nastavitelné) a do logu píše, jestli zařízení odpovídá aspoň přes web.
Zařízení samo čeká na klienta ~90 s, pak se vrátí do AP. Když airView už běží
(ve webu „Wireless Mode: Spectrum Analyzer“), AirViewer se připojí rovnou bez nového přepínání.

Za běhu: server airView na zařízení má hlídače nečinnosti – když klient chvíli nic nepošle,
server skončí a zařízení se vrátí do AP. AirViewer se proto ptá stejně jako originální klient:
interval dotazů se přizpůsobí tempu snímků (začíná na 100 ms, ustálí se zhruba na dvou
dotazech na snímek) a na odpověď čeká 2 s, pak se zeptá znovu. Rocket M5 občas na spojení
přestane odpovídat (snímky přitom dál vznikají) – po 6 s ticha AirViewer naváže nové spojení,
a pokud už airView neběží, zapne ho znovu přes web (nejvýš 3× po sobě bez nových dat).

### Rozšířené nastavení
- **Webové rozhraní** – HTTPS/HTTP a port (lze zadat i do adresy, např. `https://10.0.0.1:8443`).
- **Port airView** – výchozí 18888.
- **Nahrávat data** – uloží `.dat` záznam (formát kompatibilní s py-ubnt-airviewer),
  přehraješ přes *Soubor → Přehrát záznam*.
- **Demo** – simulovaná data bez zařízení.

Příkazová řádka (volitelné): `AirViewer.exe --host 10.10.6.200 --user ubnt --password xxx --range 5150-5875`

## Protokol

1. `POST /login.cgi` (username, password) → session cookie `AIROS_*`
2. `POST /airview.cgi` `start=1` → rádio přejde do režimu airView
3. TCP `18888`, textové řádky: `CONNECT: ` · `REQUEST RANGE: <Hz>,<Hz>` → `SCAN RANGE: …` ·
   `START SCAN: ` / `STOP SCAN: ` → `RESULT: 0` · `GET FRAME: <č>` → `FRAME: <č>,<dBm>,<dBm>,…`

Základ převzat z [AnyWi/py-ubnt-airviewer](https://github.com/AnyWi/py-ubnt-airviewer) (BSD),
chování dotazování podle originálního klienta `airview.jar` z firmwaru (třída
`TCPConnection_v2`): `GET FRAME` vždy s číslem snímku (první dotaz `-9223372036854775808`,
pak číslo snímku + 1, pak číslo posledního přijatého snímku; když nic nového není, zařízení
odpoví `FRAME: <č>,` bez hodnot), adaptivní interval dotazů, čekání na odpověď max. 2 s,
změna rozsahu `STOP SCAN` → `REQUEST RANGE` → `START SCAN`. Server (`spectralserver`, spouští
ho `/sbin/airview`) po skončení kvůli nečinnosti provede soft restart a vrátí zařízení do AP;
`airview.cgi start=1` ho spustí jen tehdy, když neběží.
airOS 8 (zařízení AC) má airView přímo ve webu a tento protokol nepoužívá.

## Sestavení

```powershell
.\build.ps1
```

Vytvoří `.venv`, nainstaluje závislosti (PySide6-Essentials, pyqtgraph, numpy, PyInstaller)
a zabalí `dist\AirViewer.exe`.

Spuštění ze zdrojáků: `.venv\Scripts\python.exe run.py`

Testování bez zařízení: `python tools\fake_device.py --http-port 28080 --airview-port 28888`
a v aplikaci adresa `127.0.0.1:28080`, port airView 28888 (Rozšířené nastavení).
