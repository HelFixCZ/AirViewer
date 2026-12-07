# AirViewer

Spektrální analyzátor pro zařízení **Ubiquiti airMAX M** (airOS 5.x / 6.x) – náhrada
původního Java klienta **airView**. Jeden soubor `AirViewer.exe` pro Windows, bez Javy:
zadáš IP adresu a přihlašovací údaje a grafy se rozběhnou.

> **English:** AirViewer is a standalone Windows replacement for Ubiquiti's Java-only airView
> spectrum analyzer client for airMAX M devices (airOS 5.x/6.x). It logs in to the device,
> starts airView and shows waterfall, waveform and real-time views. The UI is in Czech;
> the protocol notes below may be useful on their own.

![AirViewer – Waterfall, Waveform a Real-time View](docs/screenshot.png)

## Funkce

- **Waterfall View** – výkon v čase (nahoře nejnovější).
- **Waveform View** – histogram: jak často se která úroveň signálu na dané frekvenci objevila.
- **Real-time View** – aktuální hodnota, průměr a maximum, průměr po 20MHz kanálech.
- **Frekvenční rozsah od – do** už při připojení i za běhu; předvolby pásem posílá samo zařízení.
- Mapa kanálů – při najetí myší ukáže frekvenci, kanál a hodnoty.
- Automatické obnovení spojení, a když se zařízení mezitím vrátí do AP, i opětovné zapnutí airView.
- Nahrávání a přehrávání záznamů (formát kompatibilní s
  [py-ubnt-airviewer](https://github.com/AnyWi/py-ubnt-airviewer)), demo režim bez zařízení.
- Ladicí log celé komunikace se zařízením (bez hesla).

## Podporovaná zařízení

airMAX **M** s airOS 5.x / 6.x a funkcí airView: Rocket M, NanoStation M, PowerBeam M,
Bullet M, NanoBridge M a další. Vyzkoušeno na **Rocket M5, firmware XM.v6.3.11**.

Zařízení airMAX **AC** (airOS 8) mají analyzátor přímo ve webovém rozhraní a tento
protokol nepoužívají.

## Spuštění

1. Stáhni `AirViewer.exe` ze stránky [Releases](../../releases), nebo si ho
   [sestav](#sestavení-ze-zdrojáků). Windows 10/11, 64 bit.
   EXE není podepsané, takže ho Windows SmartScreen může při prvním spuštění zablokovat
   (*Další informace → Přesto spustit*).
2. Zadej IP adresu zařízení, uživatele a heslo a klikni na **Připojit**.
3. Aplikace se přihlásí do webu zařízení, zapne airView a začne kreslit.

> **Pozor:** během skenování zařízení **přeruší veškerý bezdrátový provoz** (stejně jako
> originální airView). Připojuj se po kabelu nebo z LAN strany, ne přes rádio, které skenuješ.
> Po odpojení klienta se zařízení samo vrátí do původního režimu.

*Zapamatovat heslo* ukládá heslo **nešifrovaně** do registru Windows
(`HKCU\Software\AirViewer`).

### Ovládání

| Akce | |
|---|---|
| Kolečko myši | zoom frekvence (všechny grafy najednou) |
| Tažení | posun |
| Dvojklik, `Ctrl+0` | celý rozsah |
| Klik na položku legendy | skrýt / zobrazit křivku |
| `Ctrl+N` / `F5` / `Ctrl+D` | připojit / připojit znovu / odpojit |
| `Ctrl+R` | vymazat nasbíraná data |
| `Ctrl+S` | uložit obrázek (PNG) |
| `Ctrl+O` | přehrát záznam |
| `Ctrl+L` | log komunikace |

Jednotlivé grafy jde skrýt v menu *Zobrazení*.

### Frekvenční rozsah

- V přihlašovacím dialogu: *Celý rozsah zařízení*, předvolba, nebo vlastní **Od / Do** v MHz.
- Za běhu v horní liště: **Rozsah od … do …** → *Použít* (nebo Enter). Tlačítko
  **Předvolby** nabízí pásma, která pošle zařízení (U-NII-1/2/2e/3, 100MHz úseky…).
- Celé pásmo (u Rocketu M5 4920–6100 MHz, 3776 bodů po 312,5 kHz) zařízení projde zhruba
  za 1 s; první snímek po spuštění může trvat déle. Užší rozsah = rychlejší obnovování.

### Rozšířené nastavení

- **Webové rozhraní** – HTTPS/HTTP a port (lze zadat i přímo do adresy, např. `https://10.0.0.1:8443`).
  Funguje i se starým TLS, které airOS 5/6 používá.
- **Port airView** – výchozí 18888.
- **Čekat na start airView** – výchozí 90 s (po zapnutí airView bývá zařízení chvíli nedostupné).
- **airView už na zařízení běží – nepřihlašovat se přes web** – jen připojení k běžícímu
  airView serveru.
- **Nahrávat data do složky** – uloží záznam `.dat`; přehraješ ho přes *Soubor → Přehrát záznam*.
- **Ukládat ladicí log** – viz níže (výchozí zapnuto).

### Příkazová řádka

```text
AirViewer.exe [--host IP] [--user ubnt] [--password HESLO] [--range 5150-5875]
              [--scheme auto|https|http] [--web-port N] [--airview-port 18888]
              [--record SLOŽKA] [--no-debug-log]
AirViewer.exe --demo
AirViewer.exe --replay záznam.dat [--speed 10]
```

Bez parametrů se otevře přihlašovací dialog. Heslo zadané na příkazové řádce je vidět
v seznamu procesů – raději ho zadávej v dialogu.

### Ladicí log

Každé připojení se ukládá do `Dokumenty\AirViewer\logs\airviewer-<IP>-<datum>.log`
(*Soubor → Otevřít složku s ladicími logy*). Obsahuje s časem v ms HTTP kroky (bez hesla),
TCP spojení a každý příkaz a odpověď zařízení včetně celých snímků. Opakovaný stejný snímek
se zapíše zkráceně, nad 200 MB už jen souhrnně. Řádky `PACE` a `STAT` ukazují interval
dotazů a průběžnou statistiku. Před sdílením logu počítej s tím, že obsahuje IP a MAC adresu
zařízení.

## Řešení potíží

- **Po připojení dlouho „Čekám, až zařízení spustí airView…“** – zařízení po zapnutí airView
  přepíná rádio a bývá i desítky sekund úplně nedostupné. AirViewer čeká až 90 s a do logu
  píše, jestli zařízení odpovídá aspoň přes web.
- **„airView server neodpovídá“** – pokud web zařízení ukazuje *Wireless Mode: Spectrum
  Analyzer*, stiskni `F5`; AirViewer se připojí rovnou bez dalšího přepínání rádia.
- **Občasný krátký výpadek (~7 s) a pak data pokračují** – Rocket M5 občas přestane na spojení
  odpovídat, přestože snímky dál vznikají. AirViewer po 6 s ticha naváže nové spojení.
- **Zařízení se vrátilo do AP** – server airView na zařízení se ukončí, když klient delší dobu
  nic nepošle. AirViewer ho v takovém případě zapne znovu (nejvýš 3× po sobě bez nových dat).

## Jak to funguje

Komunikace probíhá ve dvou krocích, vše je v [`airviewer/protocol.py`](airviewer/protocol.py).

**1. Web zařízení (HTTP/HTTPS)**

1. `GET /login.cgi` → session cookie, `POST /login.cgi` (`username`, `password`, `uri`).
2. `GET /status.cgi` → model, firmware, MAC (jen pro informaci).
3. `POST /airview.cgi` `start=1` → zařízení spustí `/sbin/airview web_start` a přepne rádio
   do režimu spektrální analýzy. Pokud airView už běží (nebo se právě vypíná), nic neudělá.

**2. airView server (TCP 18888, textové řádky ukončené `\n`)**

| Klient | Zařízení |
|---|---|
| `CONNECT: ` | `CONFIGURATION: 2,<firmware>,<datum>,…,<pásma od\|do\|název~…>,<rozlišení Hz>,<kanál\|Hz\|šířka~…>,,1,dbm,…,1,-150,<min MHz>,<max MHz>` |
| `REQUEST RANGE: <od Hz>,<do Hz>` | `SCAN RANGE: <od Hz>,<do Hz>` (případně opravený rozsah) |
| `START SCAN: ` / `STOP SCAN: ` | `RESULT: 0` |
| `GET FRAME: <číslo>` | `FRAME: <číslo>,<dBm>,<dBm>,…` nebo `FRAME: <číslo>,` (nic nového) |

Chování dotazování převzaté z originálního klienta `airview.jar` (třída
`com.ubnt.device.remote.tcp.TCPConnection_v2`):

- `GET FRAME` vždy nese číslo snímku: první dotaz `-9223372036854775808` (Java
  `Long.MIN_VALUE`), po první odpovědi číslo snímku + 1, dál číslo posledního přijatého snímku.
- Dotazy v pevném rytmu s adaptivním intervalem: začíná na 100 ms; když na jeden nový snímek
  připadne víc než jedna odpověď „nic nového“, interval se prodlouží. Ustálí se zhruba na dvou
  dotazech na snímek.
- Na odpověď se čeká nejvýš 2 s, pak přijde další dotaz.
- Změna rozsahu: `STOP SCAN` → `REQUEST RANGE` → `START SCAN`.
- Hned po `START SCAN` vrací zařízení snímek 0 se samými `-150` (ještě nemá data).

Na straně zařízení běží `spectralserver` ve smyčce skriptu `/sbin/airview`. Když delší dobu
nedostane požadavek, ukončí se. Skript pak provede soft restart a vrátí zařízení do
původního režimu (AP / stanice).

Na rozdíl od originálu AirViewer navíc po 6 s bez odpovědi naváže nové spojení. Když už port
18888 spojení odmítá a web odpovídá, pošle znovu `airview.cgi start=1`.

Formát záznamu (stejný jako u py-ubnt-airviewer): na každém řádku `<unix čas>\x01<řádek protokolu>`.

## Sestavení ze zdrojáků

Potřeba je Python 3.12 (64 bit) pro Windows.

```powershell
.\build.ps1
```

Skript vytvoří virtuální prostředí `.venv`, nainstaluje závislosti z
[`requirements.txt`](requirements.txt) (PySide6-Essentials, pyqtgraph, numpy, PyInstaller)
a zabalí `dist\AirViewer.exe`. Když je `AirViewer.exe` zrovna spuštěný, použij jiný název:
`.\build.ps1 -Name AirViewer-test`.

Spuštění ze zdrojáků:

```powershell
.venv\Scripts\python.exe run.py
```

### Testování bez zařízení

[`tools/fake_device.py`](tools/fake_device.py) simuluje web i airView server zařízení
(přihlášení `ubnt` / `ubnt`):

```powershell
.venv\Scripts\python.exe tools\fake_device.py --http-port 28080 --airview-port 28888
```

V aplikaci pak zadej adresu `http://127.0.0.1:28080` a v rozšířeném nastavení port airView 28888.
Simulátor umí napodobit i chyby skutečného zařízení – `--idle-exit`, `--teardown`,
`--hang-prob`, `--hang-after`, `--lose-every`, `--stall` (podrobnosti v `--help`).

### Struktura

```text
airviewer/protocol.py   komunikace se zařízením, simulátor dat, přehrávání záznamů
airviewer/app.py        GUI (PySide6 + pyqtgraph)
run.py                  vstupní bod
build.ps1               sestavení EXE (PyInstaller)
tools/fake_device.py    simulátor zařízení pro testy
tools/make_icon.py      generuje ikonu aplikace
```

## Poděkování a upozornění

- Základ protokolu pochází z projektu
  [AnyWi/py-ubnt-airviewer](https://github.com/AnyWi/py-ubnt-airviewer) (BSD).
- Projekt není nijak spojen se společností Ubiquiti Inc. ani jí podporován. Ubiquiti, airMAX,
  airOS a airView jsou ochranné známky Ubiquiti Inc.
- Repozitář neobsahuje žádné soubory z firmwaru Ubiquiti ani originální `airview.jar`.
