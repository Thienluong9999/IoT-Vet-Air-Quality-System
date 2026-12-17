"""Where did the firmware thresholds -13.1 / 33.1 / 176.9 actually come from?

Runs the notebook's K-Means recipe on every candidate signal in TD3 and reports
which one's centroids/boundaries match the hard-coded values in ML_core1.ino.
"""

from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans

from retrain_gas_index import MA_WINDOW, MEDIAN_WINDOW, EPS, ROOT

XLSX = ROOT / "MLTrain_Notebook/datasets/train/TD3_ESP32_SMELL.xlsx"
TARGET = np.array([-13.1, 33.1, 176.9])


def pct(s):
    med = s.rolling(MEDIAN_WINDOW, min_periods=1).median()
    base = med.rolling(MA_WINDOW, min_periods=1).mean()
    return ((med - base) / (base + EPS)) * 100.0


def kmeans_split(y, k=4):
    X = np.asarray(y, dtype=float).reshape(-1, 1)
    km = KMeans(n_clusters=k, random_state=42, n_init=10).fit(X)
    c = np.sort(km.cluster_centers_.flatten())
    b = [(c[i] + c[i + 1]) / 2 for i in range(k - 1)]
    return c, np.array(b), int((np.digitize(X.ravel(), b) == 3).sum())


raw = pd.read_excel(XLSX, sheet_name=0, header=None)
hdr = next(i for i in range(15)
           if any("date" in str(v).lower() for v in raw.iloc[i])
           and any("time" in str(v).lower() for v in raw.iloc[i]))
d = raw.iloc[hdr + 1:].copy()
d.columns = range(raw.shape[1])
d = d[pd.to_numeric(d[5], errors="coerce").notna()].reset_index(drop=True)

signals = {}
for name, col in [("MQ2", 5), ("MQ3", 6), ("MQ4", 7),
                  ("Temperature", 3), ("Humidity", 4)]:
    signals[name] = pct(pd.to_numeric(d[col], errors="coerce"))
n2, n3, n4 = (pd.to_numeric(d[c], errors="coerce") for c in (5, 6, 7))
signals["Gas_Index_fused"] = pct((n2 + n3 + n4) / 3.0)
signals["Gas_Index_norm"] = pct(((n2 / 4095 + n3 / 4095 + n4 / 4095) / 3.0))
signals["MQ2_raw_over4095"] = pct(n2 / 4095)

print(f"{len(d):,} rows | firmware target boundaries: {TARGET}\n")
print(f"{'signal':<20}{'range %':>20}  {'centroids L0-L3':<46} {'boundaries':<26} close")
for name, y in signals.items():
    y = y.replace([np.inf, -np.nan], np.nan).dropna()
    c, b, n3cnt = kmeans_split(y)
    err = float(np.max(np.abs(b - TARGET) / np.maximum(np.abs(TARGET), 1)))
    print(f"{name:<20}{f'[{y.min():.1f}, {y.max():.1f}]':>20}  "
          f"{np.array2string(c, precision=2, floatmode='fixed'):<46} "
          f"{np.array2string(b, precision=1, floatmode='fixed'):<26} "
          f"max rel.err {err:.2f}  L3={n3cnt}")
