"""Dataset + retrain verdict for TD3 (the only file used for fitting).

Answers four questions with measurements, not prose:
  1. Is the recorded year actually complete and clean?  (gaps, saturation, stuck runs, DHT11 range)
  2. Does the signal drift over the year, and does that invalidate one static K-Means threshold set?
  3. Is the label balance usable?  (L3 is a handful of samples - how many, in how many episodes?)
  4. Is the 10.59% at t+18 a property of the data or of the one-pass online SGD fit?
     -> compare against an offline least-squares solve and against multi-epoch online SGD.

Run: python audit_dataset.py   (re-reads the xlsx, a few minutes)
"""
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, ".")
from retrain_gas_index import LAGS, LR, L2_LAMBDA, build, fit_kmeans, load, log, to_level

ROOT = sys.path[0] or "."


def q(x, ps=(0.5, 1, 5, 25, 50, 75, 95, 99, 99.9)):
    v = np.percentile(np.asarray(x, float), ps)
    return "  ".join(f"p{p}={a:.3f}" for p, a in zip(ps, v))


def longest_identical_run(a):
    a = np.asarray(a)
    if len(a) == 0:
        return 0, 0
    brk = np.flatnonzero(a[1:] != a[:-1])
    starts = np.concatenate([[0], brk + 1])
    ends = np.concatenate([brk + 1, [len(a)]])
    ln = ends - starts
    i = int(np.argmax(ln))
    return int(ln[i]), int(starts[i])


def episodes(mask):
    """contiguous True runs -> (count, total length, length percentiles)"""
    m = np.asarray(mask, bool)
    d = np.diff(np.concatenate([[0], m.view(np.int8), [0]]))
    st = np.flatnonzero(d == 1)
    en = np.flatnonzero(d == -1)
    ln = en - st
    return len(ln), int(ln.sum()), (np.percentile(ln, [50, 90]).tolist() if len(ln) else [0, 0])


# ------------------------------------------------------------------ integrity
def integrity(df, dt_s):
    log("\n===== 1. INTEGRITY =====")
    ts = df["Timestamp"]
    span_s = (ts.max() - ts.min()).total_seconds()
    expect = int(span_s / dt_s) + 1
    log(f"span {ts.min()} -> {ts.max()}  = {span_s/86400:.1f} days")
    log(f"rows {len(df):,}  expected at {dt_s:.0f}s {expect:,}  coverage {100*len(df)/expect:.2f}%  "
        f"missing ~{expect-len(df):,} samples = {(expect-len(df))*dt_s/3600:.1f} h")

    g = ts.diff().dt.total_seconds().dropna()
    for thr, lbl in ((1.5 * dt_s, ">1.5x cadence"), (60, ">60 s"), (600, ">10 min"),
                     (3600, ">1 h"), (86400, ">1 day")):
        s = g[g > thr]
        lost = float(s.sum())
        log(f"  gaps {lbl:<16} {len(s):>5,} events   lost {lost/3600:>7.2f} h   "
            f"max {s.max()/60 if len(s) else 0:.1f} min")
    top = g.nlargest(8)
    log("  largest gaps: " + ", ".join(f"{ts.iloc[i-1].date()} {v/3600:.2f}h"
                                       for v, i in zip(top.values, top.index)))
    bym = ts.dt.to_period("M").value_counts().sort_index()
    ideal = dt_s and (86400 / dt_s)
    log("  per-month rows (share of that month's ideal 30-day count):")
    for p, c in bym.items():
        log(f"    {p}  {c:>7,}   {100*c/(ideal*p.days_in_month):5.1f}%")
    log(f"  months present: {len(bym)} of the {int(np.ceil(span_s/86400/30.44))} the span implies")

    log("  per-channel:")
    for c in ["MQ2", "MQ3", "MQ4", "Temperature", "Humidity"]:
        v = df[c].astype(float)
        z = int((v == 0).sum())
        sat = int((v >= 4095).sum())
        run, at = longest_identical_run(v.values)
        log(f"    {c:<12} min {v.min():8.2f} max {v.max():8.2f} mean {v.mean():8.2f} std {v.std():7.2f} "
            f"| zeros {z:>5,}  full-scale {sat:>5,}  distinct {v.nunique():>6,}  "
            f"longest identical run {run:>5,} samples ({run*dt_s/60:.1f} min) at row {at:,}")
    t, h = df["Temperature"].astype(float), df["Humidity"].astype(float)
    log(f"  DHT11 sanity: temp outside [0,50]C {int(((t<0)|(t>50)).sum()):,}  "
        f"humidity outside [20,95]% {int(((h<20)|(h>95)).sum()):,}  "
        f"humidity integer-valued {int((h==h.round()).sum()):,}/{len(h):,}")


# ------------------------------------------------------------------ drift
def drift(df, d, dt_s):
    log("\n===== 2. DRIFT / STATIONARITY =====")
    dfx = df.copy()
    dfx["gas_pct"] = d["gas_pct"].values
    dfx["gas_index"] = d["gas_index"].values
    dfx["month"] = dfx["Timestamp"].dt.to_period("M")
    tab = dfx.groupby("month")[["MQ2", "MQ3", "MQ4", "Temperature", "Humidity", "gas_index"]].median()
    log(tab.round(3).to_string())
    for c in ["MQ2", "MQ3", "MQ4", "gas_index"]:
        a, b = tab[c].iloc[0], tab[c].iloc[-1]
        log(f"  {c:<11} first-month median {a:8.3f} -> last-month {b:8.3f}   drift {100*(b-a)/a:+7.2f}%")
    half = len(dfx) // 2
    t0 = dfx["Timestamp"].iloc[0]
    cal30 = (dfx["Timestamp"] < t0 + pd.Timedelta(days=30)).values
    # NOTE: the file is 14 disconnected blocks, so a ROW slice is not a time slice.
    # "first 30 days" here means the first 30 CALENDAR days, i.e. the Jan 9-10 block.
    masks = (("first half of rows", np.ones(len(dfx), bool)),
             ("first 30 calendar days", cal30),
             ("after 30 calendar days", ~cal30))
    for name, mk in masks:
        s = dfx.iloc[:half] if name.startswith("first half") else dfx[mk]
        cm = np.corrcoef(np.stack([s[c].values for c in ("MQ2", "MQ3", "MQ4")]))
        log(f"  r(MQ2,MQ3)={cm[0,1]:.3f} r(MQ2,MQ4)={cm[0,2]:.3f} r(MQ3,MQ4)={cm[1,2]:.3f}   "
            f"[{name}, n={len(s):,}]")
    for name, s in (("second half of rows", dfx.iloc[half:]),):
        cm = np.corrcoef(np.stack([s[c].values for c in ("MQ2", "MQ3", "MQ4")]))
        log(f"  r(MQ2,MQ3)={cm[0,1]:.3f} r(MQ2,MQ4)={cm[0,2]:.3f} r(MQ3,MQ4)={cm[1,2]:.3f}   "
            f"[{name}, n={len(s):,}]")
    log(f"  gas_pct std first half {d['gas_pct'].values[:half].std():.3f}  "
        f"second half {d['gas_pct'].values[half:].std():.3f}")


# ------------------------------------------------------------------ labels
def labels(d, bounds, dt_s):
    log("\n===== 3. LABEL BALANCE =====")
    lvl = to_level(d["gas_pct"].values, bounds)
    n = len(lvl)
    for i in range(4):
        c = int((lvl == i).sum())
        log(f"  L{i}: {c:>8,} samples  {100*c/n:6.3f}%   = {c*dt_s/3600:6.2f} h of the year")
    for i in (2, 3):
        cnt, tot, pc = episodes(lvl >= i if i == 2 else lvl == i)
        log(f"  {'L2+' if i==2 else 'L3 '} episodes: {cnt:,} runs, {tot*dt_s/3600:.2f} h total, "
            f"median length {pc[0]:.0f} samples ({pc[0]*dt_s/60:.1f} min), p90 {pc[1]:.0f}")
    cnt, tot, pc = episodes(lvl == 3)
    log(f"  L3 alone: the k=4 upper boundary rests on {tot:,} samples in {cnt} runs "
        f"-> {tot/max(cnt,1):.0f} samples per run on average")
    log(f"  gas_pct quantiles: {q(d['gas_pct'].values)}")
    log(f"  hourly mean gas_pct (diurnal):")
    hh = pd.Series(d["gas_pct"].values).groupby(d["Hour"].values).mean()
    log("    " + "  ".join(f"{int(k):02d}h:{v:+.2f}" for k, v in hh.items()))


# ------------------------------------------------------------------ predictability
def predictability(d, bounds, dt_s):
    log("\n===== 4. PREDICTABILITY: is 10.59% the data's ceiling or the fit's? =====")
    X = np.column_stack([d["gas_z"].shift(l).fillna(0.0).values for l in LAGS]
                        + [d["Temperature_z"].values, d["Humidity_z"].values,
                           np.sin(2 * np.pi * d.Hour / 24), np.cos(2 * np.pi * d.Hour / 24)])
    y = d["gas_pct"].values.astype(float)
    for name, steps in (("t+5", 5), ("t+18", 18), ("t+24", 24)):
        n = len(y)
        yf = np.full(n, np.nan)
        yf[:n - steps] = y[steps:]
        delta = yf - y
        warm = 360
        split = n // 2
        m = np.arange(split, n)
        m = m[~np.isnan(delta[m])]
        pers = float(np.sqrt(np.mean(delta[m] ** 2)))
        # offline least squares on the first half, scored on the second half -> linear ceiling
        A = np.column_stack([X[warm:split], np.ones(split - warm)])
        coef = np.linalg.lstsq(A, delta[warm:split], rcond=None)[0]
        lin = np.column_stack([X[m], np.ones(len(m))]) @ coef
        r_lin = float(np.sqrt(np.mean((delta[m] - lin) ** 2)))
        # online SGD, 1 / 3 / 10 passes, always scored on the second half
        outs = {}
        for epochs in (1, 3, 10):
            w = np.zeros(X.shape[1])
            b = 0.0
            dh = np.zeros(n)
            for _ in range(epochs):
                for i in range(warm, n - steps):
                    xi = X[i]
                    e = xi @ w + b - delta[i]
                    w -= LR * (e * xi + L2_LAMBDA * w)
                    b -= LR * e
            dh[m] = X[m] @ w + b
            outs[epochs] = (float(np.sqrt(np.mean((delta[m] - dh[m]) ** 2))), np.abs(w).sum(), b)
        log(f"  {name} ({steps*dt_s/60:.1f} min)  persistence RMSE {pers:.4f}")
        log(f"    offline LS on first half   RMSE {r_lin:.4f}  improvement {100*(pers-r_lin)/pers:+6.2f}%  "
            f"|w| {np.abs(coef[:8]).sum():.4f}")
        for ep, (r, wn, bb) in outs.items():
            log(f"    online SGD x{ep:<2d} pass       RMSE {r:.4f}  improvement {100*(pers-r)/pers:+6.2f}%  "
                f"|w| {wn:.4f}  bias {bb:+.4f}")
        # how much of the target is even there to predict
        log(f"    target delta: std {np.nanstd(delta[m]):.3f}  {q(delta[m][~np.isnan(delta[m])])}")


def cross_site(dt_s):
    log("\n===== 5. TD1 vs TD3 (why TD1 cannot validate TD3 thresholds) =====")
    try:
        d3 = np.load(f"{ROOT}/_cache_TD3.npz", allow_pickle=True)
    except OSError:
        log("  no cache, skipped")
        return
    for tag in ("TD1_p1", "TD1_p2"):
        try:
            x = np.load(f"{ROOT}/_cache_{tag}.npz", allow_pickle=True)
        except OSError:
            continue
        log(f"  {tag}: {len(x['MQ2']):,} rows")
        for c in ("MQ2", "MQ3", "MQ4", "Temperature", "Humidity"):
            a = np.asarray(d3[c], float)
            b = np.asarray(x[c], float)
            log(f"    {c:<12} TD3 median {np.median(a):8.1f} iqr {np.percentile(a,75)-np.percentile(a,25):7.1f}"
                f"   |   TD1 median {np.median(b):8.1f} iqr {np.percentile(b,75)-np.percentile(b,25):7.1f}"
                f"   shift {100*(np.median(b)-np.median(a))/max(np.median(a),1e-9):+7.1f}%")


def main():
    df, dt_s = load()
    integrity(df, dt_s)
    d, gas_raw = build(df)
    drift(df, d, dt_s)
    centers, bounds, lab, sil = fit_kmeans(d["gas_pct"])
    labels(d, bounds, dt_s)
    cross_site(dt_s)
    predictability(d, bounds, dt_s)


if __name__ == "__main__":
    main()
