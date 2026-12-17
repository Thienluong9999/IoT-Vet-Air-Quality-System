"""Two window-semantics questions, both measured on the full TD3 year.

A) Shortening the firmware warm-up gate. The training pipeline uses min_periods=1
   (retrain_gas_index.pct_and_z), so a device that has only n samples of history and
   averages them is computing exactly a trailing window of length n. "warm-up = k"
   therefore needs no per-boot simulation: recompute the year with the baseline window
   set to k and diff against the converged 360.

B) Running the sampling loop at 19 s instead of 10 s. Every window in the firmware is
   in SAMPLES, so this is a pure stride experiment: read the sensor every s-th sample,
   keep MA_WINDOW = 360, and see what the same K-Means boundaries now say.
"""
import json

import numpy as np
import pandas as pd
from retrain_gas_index import EPS, MA_WINDOW, MEDIAN_WINDOW, log, to_level

BOUNDS = json.load(open("retrain_report.json"))["kmeans_bounds_pct"]
z = np.load("_cache_TD3.npz")
med = np.mean([pd.Series(z[c].astype(float)).rolling(MEDIAN_WINDOW, min_periods=1).median().to_numpy()
               for c in ("MQ2", "MQ3", "MQ4")], axis=0)
gas = med / 4095.0
N = len(gas)
idx = np.arange(N)


def trailing_mean(a, k):
    c = np.cumsum(np.insert(a, 0, 0.0))
    lo = np.maximum(0, idx[:len(a)] - k + 1)
    return (c[np.arange(len(a)) + 1] - c[lo]) / (np.arange(len(a)) + 1 - lo)


def pct_for(a, k):
    b = trailing_mean(a, k)
    return (a - b) / (b + EPS) * 100.0


full = pct_for(gas, MA_WINDOW)
lvl_full = to_level(full, BOUNDS)
sl = slice(MA_WINDOW, None)          # drop the file's own cold start
log(f"TD3 {N} samples, bounds {BOUNDS}, evaluated on rows {MA_WINDOW}..{N}")
log(f"steady L2+ share {np.mean(lvl_full[sl] >= 2)*100:.3f}%\n")

log("=== A) warm-up shortened: pct error vs the converged 360-sample baseline ===")
log(f"{'samples':>8} {'minutes':>8} | {'mean|dP|':>9} {'p95|dP|':>9} {'level differs':>14} "
    f"{'false L2+':>10} {'missed L2+':>11}")
for k in (1, 3, 5, 10, 20, 30, 60, 90, 120, 180, 240, 300, 360):
    p = pct_for(gas, k)
    lv = to_level(p, BOUNDS)
    d = np.abs(p[sl] - full[sl])
    log(f"{k:>8} {k*10/60:>7.0f}m | {d.mean():>9.2f} {np.percentile(d, 95):>9.1f} "
        f"{np.mean(lv[sl] != lvl_full[sl])*100:>13.2f}% "
        f"{np.mean((lv[sl] >= 2) & (lvl_full[sl] < 2))*100:>9.3f}% "
        f"{np.mean((lv[sl] < 2) & (lvl_full[sl] >= 2))*100:>10.3f}%")

log("\n=== B) sampling loop slowed down, windows still counted in samples ===")
log(f"{'stride':>7} {'period':>7} {'MA360 =':>9} {'lag18 =':>9} {'t+18 =':>8} | "
    f"{'L0%':>6} {'L1%':>6} {'L2%':>6} {'L3%':>6} {'L2+%':>6} | {'level agrees':>12}")
truth = np.bincount(lvl_full[sl], minlength=4) / len(range(MA_WINDOW, N))
for s in (1, 2, 3, 4):
    g = gas[::s]
    lv = to_level(pct_for(g, MA_WINDOW), BOUNDS)
    aligned = lv[idx[sl] // s]                       # what the device would report
    share = np.bincount(lv, minlength=4) / len(lv)
    log(f"{s:>7} {s*10:>6} s {s*MA_WINDOW*10/60:>8.0f}m {s*18*10/60:>8.1f}m {s*18*10:>7.0f}s | "
        f"{share[0]*100:>5.1f} {share[1]*100:>5.1f} {share[2]*100:>5.1f} {share[3]*100:>5.1f} "
        f"{np.mean(lv >= 2)*100:>5.2f} | {np.mean(aligned == lvl_full[sl])*100:>11.2f}%")
log(f"\nreference at stride 1 (10 s as trained):  "
    f"{truth[0]*100:.1f} {truth[1]*100:.1f} {truth[2]*100:.1f} {truth[3]*100:.1f}")
