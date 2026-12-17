"""Honest metrics for the three forecast variants that matter, at all three
shipped horizons, after removing the H-step lookahead documented in
check_causal_online.py:

  persistence    d_hat = 0                     (the baseline nobody printed)
  causal online  update delayed by H samples   (what a device could actually do)
  frozen static  the exported w/b in the firmware (what ML_core1.ino does today)
  leaky online   train_molr as committed        (the +10.59% headline)

For each: RMSE + improvement, level accuracy, L2+ alarm precision/recall, and the
early-warning lead-time distribution. Run: python check_causal_metrics.py
"""
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, ".")
from retrain_gas_index import (LAGS, LR, L2_LAMBDA, build, lead_time, load, log,
                               to_level, train_molr)

HORIZONS = {"t+5": 5, "t+18": 18, "t+24": 24}


def rmse(a, b):
    return float(np.sqrt(np.mean((np.asarray(a) - np.asarray(b)) ** 2)))


def causal_online(X, delta, delay, n):
    w = np.zeros(X.shape[1])
    b = 0.0
    dh = np.full(n, np.nan)
    for i in range(n):
        if not np.isnan(delta[i]):
            dh[i] = X[i] @ w + b
        j = i - delay
        if 0 <= j < n and not np.isnan(delta[j]):
            e = X[j] @ w + b - delta[j]
            w -= LR * (e * X[j] + L2_LAMBDA * w)
            b -= LR * e
    return dh, w, b


def classify(tag, d_hat, y, y_fut, bounds, dt_s, split):
    m = np.arange(split, len(y))
    m = m[~np.isnan(y_fut[m]) & ~np.isnan(d_hat[m])]
    pers = rmse(y_fut[m] - y[m], 0.0)
    r = rmse(y_fut[m] - y[m], d_hat[m])
    fut_lvl = to_level(y_fut[m], bounds)
    pred_lvl = to_level(y[m] + d_hat[m], bounds)
    acc = float(np.mean(pred_lvl == fut_lvl))
    pa, ta = pred_lvl >= 2, fut_lvl >= 2
    tp = int(np.sum(pa & ta))
    prec = tp / pa.sum() if pa.sum() else float("nan")
    rec = tp / ta.sum() if ta.sum() else float("nan")
    log(f"    {tag:<24} RMSE {r:.4f} ({100*(pers-r)/pers:+7.2f}%)  level acc {acc*100:6.2f}%  "
        f"alarm P {prec:.4f} R {rec:.4f}  n_pred {int(pa.sum()):>6,}")
    return {"rmse": round(r, 4), "improvement_pct": round(100 * (pers - r) / pers, 2),
            "level_accuracy": round(acc, 4), "alarm_precision": round(prec, 4),
            "alarm_recall": round(rec, 4), "n_pred_alarms": int(pa.sum())}


def main():
    df, dt_s = load()
    d, _gas = build(df)
    rep = json.loads(Path("retrain_report.json").read_text(encoding="utf8"))
    bounds = rep["kmeans_bounds_pct"]
    y = d["gas_pct"].values.astype(float)
    n = len(y)
    X = np.column_stack([d["gas_z"].shift(l).fillna(0.0).values for l in LAGS]
                        + [d["Temperature_z"].values, d["Humidity_z"].values,
                           np.sin(2 * np.pi * d.Hour / 24), np.cos(2 * np.pi * d.Hour / 24)])
    split = n // 2
    out = {}

    for name, H in HORIZONS.items():
        y_fut = np.full(n, np.nan)
        y_fut[:n - H] = y[H:]
        delta = y_fut - y
        log(f"\n===== {name} ({H*dt_s/60:.1f} min), bounds {bounds} =====")
        variants = {}
        variants["persistence"] = np.zeros(n)
        w_l, b_l, dh_leak, _yf = train_molr(X, y, H)
        variants["leaky online (committed)"] = dh_leak
        dh_c, w_c, b_c = causal_online(X, delta, H, n)
        variants[f"causal online (delay {H})"] = dh_c
        variants["frozen static (firmware)"] = X @ w_l + b_l
        out[name] = {}
        for tag, dh in variants.items():
            out[name][tag] = classify(tag, np.nan_to_num(dh, nan=0.0), y, y_fut, bounds, dt_s, split)
        log("    early-warning lead time over L2+ onsets of the ACTUAL level at t+H:")
        for tag, dh in (("persistence", variants["persistence"]),
                        ("leaky online", dh_leak),
                        ("causal online", dh_c),
                        ("frozen static", variants["frozen static (firmware)"])):
            lt = lead_time(dt_s, y, np.nan_to_num(dh, nan=0.0), y_fut, bounds, split)
            out[name].setdefault("lead_time", {})[tag] = lt
            log(f"      {tag:<15} onsets {lt['n_L2_onsets']}  detected {lt['detected_pct']}%  "
                f"median lead {lt['median_lead_s']}s  p25 {lt['p25_lead_s']}s  p75 {lt['p75_lead_s']}s")

    Path("causal_metrics.json").write_text(json.dumps(out, indent=1), encoding="utf8")
    log("\nwrote causal_metrics.json")


if __name__ == "__main__":
    main()
