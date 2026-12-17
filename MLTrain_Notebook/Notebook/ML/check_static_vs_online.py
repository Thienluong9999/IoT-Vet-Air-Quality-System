"""Why does retrain_report.json claim +10.59% at t+18 while the SAME weights,
applied statically, score about 0%?

`train_molr()` is evaluated *prequentially*: d_hat[i] is produced by the weights
as they stood at step i, i.e. a model that keeps adapting. The firmware instead
flashes ONE frozen `float w[8]` + bias, i.e. the weights at the end of the pass.
With lr*lambda = 1e-5 the online learner has an effective memory of 1/(lr*lambda)
= 1e5 steps = ~11.6 days, so the frozen vector is only a local fit to the tail of
the series. This script measures both regimes on identical data.

Also prints the contiguous-block structure of TD3, because the "year" is really
~13 monthly snippets and every rolling window silently crosses those seams.

Run: python check_static_vs_online.py
"""
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, ".")
from retrain_gas_index import LAGS, LR, L2_LAMBDA, build, load, log, train_molr

H = 18


def rmse(a, b):
    return float(np.sqrt(np.mean((np.asarray(a) - np.asarray(b)) ** 2)))


def blocks(ts, dt_s):
    """Contiguous runs separated by a gap > 1 day."""
    g = ts.diff().dt.total_seconds().values
    brk = np.flatnonzero(np.nan_to_num(g, nan=0.0) > 86400)
    starts = np.concatenate([[1], brk + 1])
    ends = np.concatenate([brk, [len(ts)]])
    log(f"\n===== TD3 CONTIGUOUS BLOCKS (gap > 1 day splits) : {len(starts)} blocks =====")
    tot = 0
    for s, e in zip(starts, ends):
        n = e - s
        tot += n
        log(f"  {ts.iloc[s]} -> {ts.iloc[e-1]}   {n:>7,} samples  {n*dt_s/3600:6.1f} h  "
            f"{100*n/len(ts):5.2f}% of the file")
    log(f"  total {tot:,} samples = {tot*10/3600:.1f} h = {tot*10/86400:.1f} days of real recording")
    return starts, ends


def main():
    df, dt_s = load()
    d, _gas = build(df)
    ts = df["Timestamp"].reset_index(drop=True)
    starts, ends = blocks(ts, dt_s)

    X = np.column_stack([d["gas_z"].shift(l).fillna(0.0).values for l in LAGS]
                        + [d["Temperature_z"].values, d["Humidity_z"].values,
                           np.sin(2 * np.pi * d.Hour / 24), np.cos(2 * np.pi * d.Hour / 24)])
    y = d["gas_pct"].values.astype(float)
    n = len(y)
    w, b, d_hat, y_fut = train_molr(X, y, H)
    delta = y_fut - y
    split = n // 2
    ok = ~np.isnan(delta)

    log(f"\n===== ONLINE (prequential, what retrain_report.json reports) vs STATIC (what gets flashed) =====")
    log(f"  lr*lambda = {LR*L2_LAMBDA:.1e}  ->  effective weight memory 1/(lr*lambda) = "
        f"{1/(LR*L2_LAMBDA):,.0f} steps = {1/(LR*L2_LAMBDA)*dt_s/86400:.1f} days")
    for lo, hi, tag in ((split, n, "eval half (last 50%)"), (n - 100000, n, "last 100k"),
                        (n - 50000, n, "last 50k"), (n - 10000, n, "last 10k"),
                        (n - 2000, n, "last 2k")):
        m = np.arange(max(lo, 0), min(hi, n))
        m = m[ok[m]]
        if len(m) < 100:
            continue
        pers = rmse(delta[m], 0.0)
        onl = rmse(delta[m], d_hat[m])
        stat = rmse(delta[m], X[m] @ w + b)
        log(f"  {tag:<22} n={len(m):>7,}  persistence {pers:.4f} | online {onl:.4f} "
        f"({100*(pers-onl)/pers:+6.2f}%) | static frozen w {stat:.4f} ({100*(pers-stat)/pers:+6.2f}%)")

    rep = json.loads(Path("retrain_report.json").read_text(encoding="utf8"))
    wr = np.array(rep["weights"]["readme_3min"]["w"], float)
    br = float(rep["weights"]["readme_3min"]["bias"])
    log(f"  exported retrain_report weights == recomputed final weights? "
        f"max|diff| {np.abs(wr - w).max():.6f}  bias {br:.6f} vs {b:.6f}")
    m = np.arange(split, n)
    m = m[ok[m]]
    log(f"  static with the EXPORTED vector on the eval half: "
        f"{rmse(delta[m], X[m] @ wr + br):.4f} "
        f"({100*(rmse(delta[m],0.0)-rmse(delta[m], X[m] @ wr + br))/rmse(delta[m],0.0):+.2f}%)")

    # a locally-fitted linear model, trained on the 100k steps before the eval window
    log("\n===== local linear ceiling (offline LS, no ridge, trained just before the window) =====")
    for K, tag in ((100000, "prev 100k"), (30000, "prev 30k"), (10000, "prev 10k")):
        te = np.arange(n - K, n)
        te = te[ok[te]]
        tr = np.arange(n - 2 * K, n - K)
        tr = tr[ok[tr]]
        if len(tr) < 1000 or len(te) < 100:
            continue
        A = np.column_stack([X[tr], np.ones(len(tr))])
        coef = np.linalg.lstsq(A, delta[tr], rcond=None)[0]
        pred = np.column_stack([X[te], np.ones(len(te))]) @ coef
        pers = rmse(delta[te], 0.0)
        log(f"  {tag:<10} -> next {K//1000}k: persistence {pers:.4f}  LS {rmse(delta[te], pred):.4f}  "
            f"({100*(pers-rmse(delta[te],pred))/pers:+6.2f}%)  |w| {np.abs(coef[:8]).sum():.4f}")

    # within-block: does any linear model beat persistence inside ONE contiguous block?
    log("\n===== inside the longest contiguous block only =====")
    i = int(np.argmax(ends - starts))
    s, e = int(starts[i]), int(ends[i])
    log(f"  block {ts.iloc[s]} -> {ts.iloc[e-1]}  ({e-s:,} samples)")
    idx = np.arange(s, min(e - H, n))
    idx = idx[ok[idx]]
    if len(idx) > 5000:
        cut = len(idx) // 2
        tr, te = idx[:cut], idx[cut:]
        A = np.column_stack([X[tr], np.ones(len(tr))])
        coef = np.linalg.lstsq(A, delta[tr], rcond=None)[0]
        pred = np.column_stack([X[te], np.ones(len(te))]) @ coef
        pers = rmse(delta[te], 0.0)
        log(f"    persistence {pers:.4f}  LS {rmse(delta[te], pred):.4f} "
            f"({100*(pers-rmse(delta[te],pred))/pers:+6.2f}%)  AR(1)-style single coef "
            f"{coef[0]:.4f}")
        onl = rmse(delta[te], d_hat[te])
        log(f"    online prequential on the same window {onl:.4f} ({100*(pers-onl)/pers:+6.2f}%)")

    # how many training targets straddle a >1-day seam?
    seam = np.zeros(n, bool)
    for s0, e0 in zip(starts, ends):
        seam[max(0, e0 - H):min(n, e0 + 360)] = True
    tr_targets = seam & ok
    log(f"\n===== SEAM CONTAMINATION =====")
    log(f"  samples whose y(t+{H}) or whose 360-sample baseline/z window crosses a >1-day seam: "
        f"{int(tr_targets.sum()):,}  ({100*tr_targets.sum()/n:.2f}% of the file)")


if __name__ == "__main__":
    main()
