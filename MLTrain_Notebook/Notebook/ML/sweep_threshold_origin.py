"""Forensic sweep: which (dataset, signal, window, median-filter) combination yields
the hard-coded firmware boundaries -13.1 / 33.1 / 176.9 ?

Caches each workbook as .npz so repeat sweeps are instant.
"""

import itertools
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans

HERE = Path(__file__).resolve().parent
DATA = HERE.parents[1] / "datasets"
TARGET = np.array([-13.1, 33.1, 176.9])
FILES = {"TD3": DATA / "train/TD3_ESP32_SMELL.xlsx",
         "TD1_p1": DATA / "validation/TD1_ESP32_SMELL_Part1.xlsx",
         "TD1_p2": DATA / "test/TD1_ESP32_SMELL_Part2.xlsx"}
WINDOWS = [60, 120, 180, 360, 720, 1440]


def load_cached(tag, path):
    npz = HERE / f"_cache_{tag}.npz"
    if npz.exists():
        z = np.load(npz)
        return {k: z[k] for k in z.files}
    raw = pd.read_excel(path, sheet_name=0, header=None)
    hdr = next(i for i in range(15)
               if any("date" in str(v).lower() for v in raw.iloc[i])
               and any("time" in str(v).lower() for v in raw.iloc[i]))
    d = raw.iloc[hdr + 1:].copy()
    d.columns = range(raw.shape[1])
    cols = {f"MQ{i}": pd.to_numeric(d[c], errors="coerce") for i, c in ((2, 5), (3, 6), (4, 7))}
    cols["Temperature"] = pd.to_numeric(d[3], errors="coerce")
    cols["Humidity"] = pd.to_numeric(d[4], errors="coerce")
    out = {k: v.values.astype(float) for k, v in cols.items()}
    np.savez(npz, **out)
    return out


def pct(med, win):
    med = med if isinstance(med, pd.Series) else pd.Series(med)
    base = med.rolling(win, min_periods=1).mean().values
    return (med.values - base) / (base + 1e-8) * 100.0


def medfilt(s, win=5, on=True):
    s = pd.Series(s)
    return (s.rolling(win, min_periods=1).median() if on else s).values


def km4(y):
    y = y[np.isfinite(y)]
    if len(y) < 4000:
        return None, None, 0
    c = np.sort(KMeans(n_clusters=4, random_state=42, n_init=3).fit(y.reshape(-1, 1)).cluster_centers_.flatten())
    return c, np.array([(c[i] + c[i + 1]) / 2 for i in range(3)]), len(y)


results = []
for tag, path in FILES.items():
    if not path.exists():
        continue
    arr = load_cached(tag, path)
    n2, n3, n4 = arr["MQ2"], arr["MQ3"], arr["MQ4"]
    sigs = {"MQ2": n2, "MQ3": n3, "MQ4": n4, "Temp": arr["Temperature"], "Hum": arr["Humidity"],
            "GasADC": (n2 + n3 + n4) / 3.0, "GasNorm": (n2 / 4095 + n3 / 4095 + n4 / 4095) / 3.0}
    print(f"{tag}: {len(n2):,} rows", flush=True)
    for (sname, sig), win, mf in itertools.product(sigs.items(), WINDOWS, [True, False]):
        y = pct(medfilt(sig, on=mf), win)
        c, b, n = km4(y)
        if c is None:
            continue
        for kind, vec in (("centroid", c[1:]), ("boundary", b)):
            err = float(np.max(np.abs(vec - TARGET) / np.abs(TARGET)))
            results.append((err, tag, sname, win, "med" if mf else "raw", kind, vec, n))

results.sort(key=lambda r: r[0])
print(f"\ntarget = {TARGET}\nbest 12 matches (max relative error across all 3 values):")
print(f"{'err':>6} {'set':<8}{'signal':<10}{'win':>6} {'filt':<5}{'kind':<10} {'values':<30}{'rows':>9}")
for e, tag, sn, win, mf, kind, vec, n in results[:12]:
    print(f"{e:6.2f} {tag:<8}{sn:<10}{win:>6} {mf:<5}{kind:<10} "
          f"{np.array2string(vec, precision=1, floatmode='fixed'):<30}{n:>9}")
