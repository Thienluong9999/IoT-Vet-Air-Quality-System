"""Where does the online learner's +10.59% actually come from, and does the
firmware get any of it?

`check_static_vs_online.py` showed that NO static linear fit on these 8 features
beats persistence at t+18 (offline LS trained locally: -0.17% / -4.17% / -1.40%,
and -0.23% inside the single 18-day September block), while the *trajectory* of
the online SGD beats it by 10-11% in every window. A model class that cannot win
statically but wins online means the gain lives in the adaptation, not in the
features. The prime suspect is the bias: `b -= LR*e` has NO ridge term, so b is
an EWMA of recent errors with memory 1/LR = 1000 steps (~2.8 h) - a local
offset corrector that no frozen (w,b) can reproduce.

This ablates it, and adds the baseline the reports never print: the LEVEL
accuracy and alarm P/R of plain persistence, without which "94.2%" is unreadable.

Run: python check_online_gain_source.py
"""
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, ".")
from retrain_gas_index import LAGS, LR, L2_LAMBDA, build, load, log, to_level

H = 18


def rmse(a, b):
    return float(np.sqrt(np.mean((np.asarray(a) - np.asarray(b)) ** 2)))


def run_online(X, delta, adapt_w, adapt_b, n):
    """Online SGD with either or both of (w, b) frozen at zero."""
    w = np.zeros(X.shape[1])
    b = 0.0
    dh = np.zeros(n)
    for i in range(n):
        if np.isnan(delta[i]):
            break
        xi = X[i]
        dh[i] = xi @ w + b
        e = dh[i] - delta[i]
        if adapt_w:
            w -= LR * (e * xi + L2_LAMBDA * w)
        if adapt_b:
            b -= LR * e
    return dh, w, b


def cls_metrics(pred_pct, y_fut, y_cur, bounds, tag):
    ok = ~np.isnan(y_fut)
    pl, fl, cl = to_level(pred_pct[ok], bounds), to_level(y_fut[ok], bounds), to_level(y_cur[ok], bounds)
    acc = float(np.mean(pl == fl))
    pa, ta = pl >= 2, fl >= 2
    tp = int(np.sum(pa & ta))
    prec = tp / pa.sum() if pa.sum() else None
    rec = tp / ta.sum() if ta.sum() else None
    log(f"  {tag:<34} level acc {acc*100:6.2f}%   alarm P {prec if prec is None else round(prec,4)!s:>7} "
        f"  R {rec if rec is None else round(rec,4)!s:>7}   n_pred_alarm {int(pa.sum()):>6,}")
    return acc, prec, rec


def main():
    df, dt_s = load()
    d, _gas = build(df)
    bounds = json.loads(Path("retrain_report.json").read_text(encoding="utf8"))["kmeans_bounds_pct"]
    log(f"  using K-Means bounds from retrain_report.json: {bounds}")

    X = np.column_stack([d["gas_z"].shift(l).fillna(0.0).values for l in LAGS]
                        + [d["Temperature_z"].values, d["Humidity_z"].values,
                           np.sin(2 * np.pi * d.Hour / 24), np.cos(2 * np.pi * d.Hour / 24)])
    y = d["gas_pct"].values.astype(float)
    n = len(y)
    y_fut = np.full(n, np.nan)
    y_fut[:n - H] = y[H:]
    delta = y_fut - y
    split = n // 2
    m = np.arange(split, n)
    m = m[~np.isnan(delta[m])]
    pers = rmse(delta[m], 0.0)

    log(f"\n===== RMSE at t+{H} on the eval half (n={len(m):,}), persistence {pers:.4f} =====")
    variants = [("full online (w+b adapt)", True, True),
                ("w adapts, bias frozen at 0", True, False),
                ("bias adapts only, w frozen 0", False, True)]
    res = {}
    for tag, aw, ab in variants:
        dh, w, b = run_online(X, delta, aw, ab, n)
        r = rmse(delta[m], dh[m])
        res[tag] = dh
        log(f"  {tag:<34} RMSE {r:.4f}  improvement {100*(pers-r)/pers:+6.2f}%  "
            f"|w| {np.abs(w).sum():.4f}  final bias {b:+.4f}")

    # bias/weight magnitude trace for the full online run
    w = np.zeros(X.shape[1])
    b = 0.0
    btr = np.zeros(n)
    wtr = np.zeros(n)
    for i in range(n):
        if np.isnan(delta[i]):
            break
        btr[i], wtr[i] = b, np.abs(w).sum()
        xi = X[i]
        e = xi @ w + b - delta[i]
        w -= LR * (e * xi + L2_LAMBDA * w)
        b -= LR * e
    log(f"\n  adaptive-bias trace on the eval half: mean {btr[m].mean():+.4f}  std {btr[m].std():.4f}  "
        f"range [{btr[m].min():+.4f},{btr[m].max():+.4f}]  vs frozen exported bias "
        f"{json.loads(Path('retrain_report.json').read_text(encoding='utf8'))['weights']['readme_3min']['bias']:+.6f}")
    log(f"  |w| trace on the eval half: mean {wtr[m].mean():.4f}  std {wtr[m].std():.4f}  "
        f"range [{wtr[m].min():.4f},{wtr[m].max():.4f}]")
    log(f"  bias std / persistence RMSE = {100*btr[m].std()/pers:.1f}%  "
        f"-> the adaptive offset alone moves the forecast by this much")

    log(f"\n===== CLASSIFICATION at t+{H}: the baseline the reports never print =====")
    ok = ~np.isnan(y_fut)
    cls_metrics(y[m], y_fut[m], y[m], bounds, "PERSISTENCE (copy current level)")
    dh_full = res["full online (w+b adapt)"]
    cls_metrics((y + dh_full)[m], y_fut[m], y[m], bounds, "online fixed  y(t)+d_hat")
    cls_metrics(y[m] + (X[m] @ w + b), y_fut[m], y[m], bounds, "static frozen weights")
    dh_wonly = res["w adapts, bias frozen at 0"]
    cls_metrics((y + dh_wonly)[m], y_fut[m], y[m], bounds, "online, bias frozen at 0")


if __name__ == "__main__":
    main()
