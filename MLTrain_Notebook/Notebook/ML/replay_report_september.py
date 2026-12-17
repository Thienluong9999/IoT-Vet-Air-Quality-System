"""The report's experiment was run on the September block, not on the whole file.

`check_correlation_windows.py` pinned `corelation matrix.png` (0.376 / 0.373 /
0.769) to the longest contiguous block, 2024-09-13 -> 09-30, resampled to 30 s and
median-filtered: measured 0.367 / 0.382 / 0.784. Nothing else in TD3 comes close
(whole file 0.240/0.369/0.535; the January block 0.853/0.804/0.950).

So replay Bảng 10 on that block with the report's own §2.2.1 pipeline and ask
whether persistence 7.0360 / AR(1) 6.8575 / MOLR 6.8808 falls out. Also run the
MOLR loop both ways, leaky and causal, at the report's t+6.

Run: python replay_report_september.py
"""
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, ".")
from retrain_gas_index import LR, L2_LAMBDA, load, log

EPS = 0.01
MEDIAN_WINDOW = 6
BASE_WINDOW = 180
LO, HI = -100.0, 400.0
H = 6


def rolling_median(x, w):
    return pd.Series(x).rolling(w, min_periods=1).median().values


def rolling_mean(x, w):
    return pd.Series(x).rolling(w, min_periods=1).mean().values


def rmse(a, b):
    return float(np.sqrt(np.mean((np.asarray(a) - np.asarray(b)) ** 2)))


def online_sgd(X, target, leaky):
    n = len(target)
    w = np.zeros(X.shape[1])
    b = 0.0
    dh = np.full(n, np.nan)
    for i in range(n):
        if not np.isnan(target[i]):
            dh[i] = X[i] @ w + b
        j = i if leaky else i - H
        if 0 <= j < n and not np.isnan(target[j]):
            e = X[j] @ w + b - target[j]
            w -= LR * (e * X[j] + L2_LAMBDA * w)
            b -= LR * e
    return dh


def main():
    df, dt_s = load()
    ts = df["Timestamp"]
    g = ts.diff().dt.total_seconds().values
    brk = np.flatnonzero(np.nan_to_num(g, nan=0.0) > 86400)
    starts = np.concatenate([[0], brk + 1])
    ends = np.concatenate([brk, [len(ts)]])
    i = int(np.argmax(ends - starts))
    s, e = int(starts[i]), int(ends[i])
    log(f"\nlongest block {ts.iloc[s]} -> {ts.iloc[e-1]}  ({e-s:,} rows at {dt_s:.0f}s)")
    blk = df.iloc[s:e]

    k = 3  # 10 s -> 30 s, the report's cadence
    mq = blk[["MQ2", "MQ3", "MQ4"]].values.astype(float)
    mq = mq[:(len(mq) // k) * k].reshape(-1, k, 3).mean(1)
    n = len(mq)
    log(f"resampled to 30 s: {n:,} rows = {n*30/3600:.1f} h")

    cmin = np.minimum.accumulate(mq, 0)
    cmax = np.maximum.accumulate(mq, 0)
    norm = (mq - cmin) / (cmax - cmin + EPS)
    gas = rolling_median(norm.mean(1), MEDIAN_WINDOW)
    base = rolling_mean(gas, BASE_WINDOW)
    pct = np.clip((gas - base) / (base + EPS) * 100.0, LO, HI)
    log(f"gas index [{gas.min():.4f},{gas.max():.4f}]  pct [{pct.min():.1f},{pct.max():.1f}] "
        f"std {pct.std():.3f}")

    cm = np.corrcoef(mq.T)
    log(f"correlation on this block at 30 s, unfiltered: r23={cm[0,1]:.3f} r24={cm[0,2]:.3f} "
        f"r34={cm[1,2]:.3f}")
    mf = np.stack([rolling_median(mq[:, j], 5) for j in range(3)], 1)
    cm = np.corrcoef(mf.T)
    log(f"correlation on this block at 30 s, median5:    r23={cm[0,1]:.3f} r24={cm[0,2]:.3f} "
        f"r34={cm[1,2]:.3f}   (report: 0.376 / 0.373 / 0.769)")

    hour = blk["Timestamp"].values[:(n * k):k]
    hh = pd.to_datetime(hour).hour.astype(float)
    t_z = np.zeros(n)
    h_z = np.zeros(n)
    for src, dst in (("Temperature", t_z), ("Humidity", h_z)):
        v = blk[src].values.astype(float)[:(n * k):k]
        r = rolling_mean(v, BASE_WINDOW)
        sd = rolling_mean((v - r) ** 2, BASE_WINDOW) ** 0.5
        dst[:] = (v - r) / np.where(sd < 1e-8, 1e-8, sd)
    gz = (pct - rolling_mean(pct, BASE_WINDOW))
    gz = gz / max(pct.std(), 1e-8)
    X = np.column_stack([gz, np.roll(gz, 1), np.roll(gz, 6), np.roll(gz, 18), t_z, h_z,
                         np.sin(2 * np.pi * hh / 24), np.cos(2 * np.pi * hh / 24)])
    X[:18] = X[18]

    warm = BASE_WINDOW
    for sig, tag in ((gas * 100.0, "absolute gas index x100"),
                     (gas * 1000.0, "absolute gas index x1000"),
                     (pct, "pct change (report §2.2.1)")):
        yf = np.full(n, np.nan)
        yf[:n - H] = sig[H:]
        cur = sig
        m = np.arange(warm, n - H)
        pers = rmse(yf[m], cur[m])
        A = np.column_stack([cur[warm:warm + len(m) // 2], np.ones(len(m) // 2)])
        coef = np.linalg.lstsq(A, yf[warm:warm + len(m) // 2], rcond=None)[0]
        ar = np.column_stack([cur[m], np.ones(len(m))]) @ coef
        log(f"\n  --- target = {tag} ---")
        log(f"    persistence RMSE {pers:.4f}")
        log(f"    AR(1) batch, fit first half of the window   RMSE {rmse(yf[m], ar):.4f}  "
            f"({100*(pers-rmse(yf[m],ar))/pers:+.2f}%)   coef {coef[0]:.5f} c {coef[1]:.5f}")
        delta = yf - cur
        for leaky in (True, False):
            dh = online_sgd(X, delta, leaky)
            mm = m[~np.isnan(dh[m])]
            r = rmse(yf[mm], cur[mm] + dh[mm])
            log(f"    MOLR 8 features, {'LEAKY ' if leaky else 'causal'} update   RMSE {r:.4f}  "
                f"({100*(pers-r)/pers:+.2f}%)")
        log(f"    BANG 10 reads: persistence 7.0360 | AR(1) 6.8575 (+2.54%) | MOLR 6.8808 (+2.21%)")


if __name__ == "__main__":
    main()
