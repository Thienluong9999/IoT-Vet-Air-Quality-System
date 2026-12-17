"""The +10.59% is a lookahead leak, not a forecast.

`train_molr()` at step i predicts delta_i = y(i+H) - y(i) using weights that were
last updated with the target at index i-1, i.e. with delta_{i-1} = y(i+H-1) - y(i-1).
Computing that target requires y(i+H-1) = y(i+17) - which is 17 samples (170 s)
AFTER the forecast origin i, for a horizon of 18 samples (180 s). The learner has
already been shown all but the last step of the answer it is being scored on.

Every earlier observation fits this explanation:
  * trivial causal trackers (EWMA of the H-shifted delta) all LOSE to persistence
  * offline least squares on the same 8 features never beats persistence
  * the frozen final weights score -0.12%  (no future left to leak at the tail)
  * only the *trajectory* scores +10.59%, with corr 0.45 against the target

The fix is to delay each weight update by H samples, so the update performed at
step i uses the target at index i-H, which needs y only up to i. That is what a
device can actually do. This script measures both.

Run: python check_causal_online.py
"""
import sys

import numpy as np

sys.path.insert(0, ".")
from retrain_gas_index import LAGS, LR, L2_LAMBDA, build, load, log

H = 18


def rmse(a, b):
    return float(np.sqrt(np.mean((np.asarray(a) - np.asarray(b)) ** 2)))


def online(X, delta, delay, n):
    """delay=0 reproduces train_molr (leaky). delay=H makes each update causal."""
    w = np.zeros(X.shape[1])
    b = 0.0
    dh = np.full(n, np.nan)
    for i in range(n):
        if not np.isnan(delta[i]):
            dh[i] = X[i] @ w + b
        j = i - delay                       # the target we are allowed to learn from now
        if 0 <= j < n and not np.isnan(delta[j]):
            e = X[j] @ w + b - delta[j]
            w -= LR * (e * X[j] + L2_LAMBDA * w)
            b -= LR * e
    return dh, w, b


def main():
    df, dt_s = load()
    d, _gas = build(df)
    y = d["gas_pct"].values.astype(float)
    n = len(y)
    y_fut = np.full(n, np.nan)
    y_fut[:n - H] = y[H:]
    delta = y_fut - y

    X = np.column_stack([d["gas_z"].shift(l).fillna(0.0).values for l in LAGS]
                        + [d["Temperature_z"].values, d["Humidity_z"].values,
                           np.sin(2 * np.pi * d.Hour / 24), np.cos(2 * np.pi * d.Hour / 24)])

    # how much of the answer does the leak hand over?
    ok = ~np.isnan(delta)
    prev = np.full(n, np.nan)
    prev[1:] = delta[:n - 1]                  # delta_{i-1} = y(i+17) - y(i-1)
    m2 = ok & ~np.isnan(prev)
    log("\n===== how correlated is the target with the target the weights just saw? =====")
    log(f"  corr(delta_i, delta_(i-1)) = {np.corrcoef(delta[m2], prev[m2])[0,1]:.4f}   "
        f"<- what the leaky update was fitted to one step before being scored")
    log("  delta_(i-1) needs y(i+17): 17 of the 18 future steps are already known")
    for k in (1, 2, 5, 17):
        p = np.full(n, np.nan)
        p[k:] = delta[:n - k]
        mm = ok & ~np.isnan(p)
        if mm.sum() > 100:
            log(f"    corr(delta_i, delta_(i-{k})) = {np.corrcoef(delta[mm], p[mm])[0,1]:+.4f}")

    split = n // 2
    m = np.arange(split, n)
    pers = rmse(delta[m], 0.0)
    log(f"\n===== t+{H} on the eval half (n={len(m):,}), persistence RMSE {pers:.4f} =====")
    for delay, tag in ((0, "delay 0  = train_molr as committed (LEAKY)"),
                       (H, f"delay {H} = causal, update uses y up to i only"),
                       (H + 1, f"delay {H+1} = causal with 1 extra sample of margin")):
        dh, w, b = online(X, delta, delay, n)
        mm = m[~np.isnan(dh[m])]
        r = rmse(delta[mm], dh[mm])
        r_st = rmse(delta[mm], X[mm] @ w + b)
        log(f"  {tag:<52} online {r:.4f} ({100*(pers-r)/pers:+7.2f}%)   "
            f"static frozen {r_st:.4f} ({100*(pers-r_st)/pers:+6.2f}%)   |w| {np.abs(w).sum():.4f}")
        mm2 = mm
        log(f"      pred std {np.nanstd(dh[mm2]):.4f}  corr with target "
            f"{np.corrcoef(dh[mm2], delta[mm2])[0,1]:+.4f}")

    log("\n===== same test at the other two shipped horizons =====")
    for HH in (5, 24):
        yf = np.full(n, np.nan)
        yf[:n - HH] = y[HH:]
        dl = yf - y
        p2 = rmse(dl[m], 0.0)
        row = []
        for delay in (0, HH):
            dh, _w, _b = online(X, dl, delay, n)
            mm = m[~np.isnan(dh[m])]
            row.append(f"delay {delay}: {rmse(dl[mm], dh[mm]):.4f} "
                       f"({100*(p2-rmse(dl[mm], dh[mm]))/p2:+.2f}%)")
        log(f"  t+{HH:<3} persistence {p2:.4f}   " + "   |   ".join(row))


if __name__ == "__main__":
    main()
