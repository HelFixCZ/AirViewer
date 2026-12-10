"""Hledání nejlepší frekvence spoje z nasbíraných snímků (bez závislosti na Qt).

Pro každou šířku kanálu (5/10/20/40 MHz) a každý střed po 5 MHz, jehož celé okno leží
v naskenovaném rozsahu, se ze snímků spočítá výkon v okně (součet binů v mW) a z jeho
průběhu v čase medián, 90. percentil a maximum. Vytížení je stejné jako v pásu kanálů
v Real-time View: podíl vzorků v okně víc než BUSY_DB nad šumovým dnem. Kandidáti se řadí podle 90. percentilu – úroveň rušení
a šumu, pod kterou je okno 90 % času. `distinct()` z nich vybere kanály, které se
navzájem nepřekrývají – skutečné alternativy místo sousedních středů téhož klidného místa.
Doporučují se jen kanály v bezlicenčních pásmech (`recommendable()`), pokud nějaký v rozsahu je.
"""
from __future__ import annotations

import dataclasses

import numpy as np

WIDTHS = (5.0, 10.0, 20.0, 40.0)        # šířky kanálu airMAX M, MHz
STEP_MHZ = 5.0                          # airMAX ladí střed po 5 MHz
BUSY_DB = 10.0                          # vzorek o tolik nad šumovým dnem = „vytížený“ (i pás kanálů)
MIN_FRAMES = 20

# 802.11n (airMAX M): přibližné minimální SNR pro MCS 0–7 a PHY rychlost jednoho proudu (Mbit/s, LGI)
MCS_SNR = (5, 7, 9, 12, 15, 18, 20, 25)
MCS_MOD = ("BPSK 1/2", "QPSK 1/2", "QPSK 3/4", "16-QAM 1/2", "16-QAM 3/4", "64-QAM 2/3", "64-QAM 3/4",
           "64-QAM 5/6")
RATE_20 = (6.5, 13.0, 19.5, 26.0, 39.0, 52.0, 58.5, 65.0)
RATE_40 = (13.5, 27.0, 40.5, 54.0, 81.0, 108.0, 121.5, 135.0)
MIMO_EXTRA_DB = 3.0                     # dva proudy potřebují zhruba o 3 dB víc
DFS_BANDS = ((5250.0, 5350.0), (5470.0, 5725.0))    # 5 GHz s povinným DFS (EU i USA); 5350–5470 není Wi-Fi
# Pásma, kde smí Wi-Fi / airMAX vysílat bez licence (2,4 GHz ISM; 5 GHz U-NII-1/2, 2e a 3 včetně EU
# BFWA do 5875 MHz) – pro oblasti 2,4 a 5 GHz (celý rozsah ladění M2 2312–2732 a M5 4920–6100).
# Mimo ně bývá ticho právě proto, že se tam vysílat nesmí, takže kanál, který z nich vybočuje, se
# nedoporučí. Jinde (900 MHz, 3 GHz) se nekontroluje.
REGION_24 = (2100.0, 2900.0)
LICENCE_FREE = (
    (REGION_24, ((2400.0, 2483.5),)),
    ((4800.0, 6200.0), ((5150.0, 5350.0), (5470.0, 5875.0))),
)


def licence_free(lo: float, hi: float) -> bool:
    """Kanál lo–hi MHz leží celý v pásmu pro bezlicenční provoz (mimo 2,4 a 5 GHz vždy True)."""
    mid = (lo + hi) / 2
    for (r0, r1), bands in LICENCE_FREE:
        if r0 <= mid <= r1:
            return any(a - 1e-6 <= lo and hi <= b + 1e-6 for a, b in bands)
    return True


def dfs_band(lo: float, hi: float) -> tuple[float, float] | None:
    """Pásmo s povinným DFS, do kterého kanál lo–hi MHz zasahuje (None = žádné)."""
    return next(((a, b) for a, b in DFS_BANDS if lo < b and hi > a), None)


def grid_anchor(f0: float, f1: float) -> float:
    """Frekvence, od které jdou středy po 5 MHz: 2,4 GHz kanály 2412 + 5k, jinde násobky 5 MHz."""
    return 2412.0 if REGION_24[0] <= f0 and f1 <= REGION_24[1] else 0.0


@dataclasses.dataclass
class Candidate:
    center: float           # MHz
    width: float            # MHz
    median: float           # dBm – výkon v okně, medián v čase
    p90: float              # dBm – 90 % času je výkon v okně pod touto úrovní
    mx: float               # dBm – maximum
    busy: float             # podíl snímků s rušením (0–1)
    noise: float            # dBm – šum v okně (odhad z šumového dna)

    @property
    def lo(self) -> float:
        return self.center - self.width / 2

    @property
    def hi(self) -> float:
        return self.center + self.width / 2

    @property
    def excess(self) -> float:
        """O kolik dB je výkon v okně 90 % času nad šumem (záporné = odhad šumu je trochu vysoko)."""
        return self.p90 - self.noise

    @property
    def dfs(self) -> bool:
        """Kanál zasahuje do pásma s povinným DFS."""
        return dfs_band(self.lo, self.hi) is not None

    @property
    def allowed(self) -> bool:
        """Kanál leží celý v pásmu pro bezlicenční provoz (viz LICENCE_FREE)."""
        return licence_free(self.lo, self.hi)


def recommendable(cands: list[Candidate]) -> list[Candidate]:
    """Kandidáti, které lze doporučit: jen v bezlicenčních pásmech; když ve skenovaném rozsahu
    žádný takový není (třeba jen licencované 4,9 GHz), pak všichni."""
    ok = [c for c in cands if c.allowed]
    return ok or list(cands)


def distinct(cands: list[Candidate]) -> list[Candidate]:
    """Kandidáti (seřazení od nejlepšího), jejichž kanály se navzájem nepřekrývají.

    Hladově: vezme nejlepší, pak vždy nejlepší další, který nezasahuje do žádného vybraného."""
    out: list[Candidate] = []
    for c in cands:
        if all(c.hi <= o.lo + 1e-6 or c.lo >= o.hi - 1e-6 for o in out):
            out.append(c)
    return out


@dataclasses.dataclass
class Rate:
    mcs: int                # index MCS (0–15)
    modulation: str
    mbps: float             # PHY rychlost


def estimate_rate(sinr: float, width: float, streams: int) -> Rate | None:
    """Hrubý odhad MCS a PHY rychlosti 802.11n z SINR; None = spoj nepoběží.

    Rádio 2×2 při nízkém SINR přejde na jeden proud (MCS 0–7), takže nikdy nevyjde hůř než 1×1."""
    rates = [r for r in (_rate(sinr, width, 1), _rate(sinr, width, 2) if streams == 2 else None) if r]
    return max(rates, key=lambda r: r.mbps) if rates else None


def _rate(sinr: float, width: float, streams: int) -> Rate | None:
    need = MIMO_EXTRA_DB if streams == 2 else 0.0
    ok = [i for i, snr in enumerate(MCS_SNR) if sinr >= snr + need]
    if not ok:
        return None
    k = ok[-1]
    per_stream = RATE_40[k] if width >= 40 else RATE_20[k] * width / 20.0
    return Rate(k + 8 * (streams - 1), MCS_MOD[k], per_stream * streams)


def scan(rows: np.ndarray, f0: float, f1: float, floor: float, nodata: float,
         busy_bins: np.ndarray | None = None, sample_bins: np.ndarray | None = None,
         widths=WIDTHS, step: float = STEP_MHZ, chunk: int = 256) -> dict[float, list[Candidate]]:
    """Vyhodnotí všechna okna; vrátí {šířka: kandidáti seřazení od nejlepšího}.

    rows – snímky (čas × biny, dBm), f0–f1 – rozsah binů v MHz, floor – šumové dno
    na bin (dBm), hodnoty ≤ nodata se počítají jako šum. busy_bins / sample_bins – počty
    vytížených / platných vzorků v každém binu (SpectrumModel.busy / samples, tedy totéž
    co pás kanálů); bez nich se spočítají z `rows`."""
    m, n = rows.shape
    out: dict[float, list[Candidate]] = {w: [] for w in widths}
    if m == 0 or n == 0 or f1 <= f0:
        return out
    binw = (f1 - f0) / n
    anchor = grid_anchor(f0, f1)
    plan = {}
    for w in widths:
        c0 = anchor + np.ceil((f0 + w / 2 - anchor) / step - 1e-9) * step
        centers = np.arange(c0, f1 - w / 2 + 1e-9, step)
        a = np.clip(np.round((centers - w / 2 - f0) / binw).astype(int), 0, n)
        b = np.clip(np.round((centers + w / 2 - f0) / binw).astype(int), 0, n)
        keep = b > a
        if keep.any():
            plan[w] = (centers[keep], a[keep], b[keep])
    if not plan:
        return out
    if busy_bins is None or sample_bins is None or len(busy_bins) != n or len(sample_bins) != n:
        valid = rows > nodata
        busy_bins = (valid & (rows > floor + BUSY_DB)).sum(axis=0)
        sample_bins = valid.sum(axis=0)
    busy_cs = np.concatenate(([0], np.cumsum(busy_bins, dtype=np.int64)))
    samp_cs = np.concatenate(([0], np.cumsum(sample_bins, dtype=np.int64)))
    power = {w: np.empty((m, len(p[0])), np.float64) for w, p in plan.items()}
    floor_mw = 10 ** (floor / 10)
    for s in range(0, m, chunk):
        blk = rows[s:s + chunk].astype(np.float64)
        lin = np.where(blk > nodata, 10 ** (blk / 10), floor_mw)
        cs = np.zeros((lin.shape[0], n + 1))
        np.cumsum(lin, axis=1, out=cs[:, 1:])
        for w, (_, a, b) in plan.items():
            power[w][s:s + chunk] = cs[:, b] - cs[:, a]
    for w, (centers, a, b) in plan.items():
        pdb = 10 * np.log10(np.maximum(power[w], 1e-30))
        noise = floor + 10 * np.log10(b - a)
        med = np.median(pdb, axis=0)
        p90 = np.percentile(pdb, 90, axis=0)
        mx = pdb.max(axis=0)
        busy = (busy_cs[b] - busy_cs[a]) / np.maximum(samp_cs[b] - samp_cs[a], 1)
        cands = [Candidate(float(c), w, float(md), float(p), float(x), float(bz), float(nz))
                 for c, md, p, x, bz, nz in zip(centers, med, p90, mx, busy, noise)]
        cands.sort(key=lambda c: (round(c.p90, 1), c.busy, c.median))
        out[w] = cands
    return out
