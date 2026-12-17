"""Re-fit MOLR with the lookahead removed and export the constants for ML_core1.ino.

`train_molr()` in retrain_gas_index.py updates the weights at step i with the target
y(i+H) - y(i), so the weights scoring step i+1 have already consumed y up to i+H-1.
The w[8]/bias currently flashed into the firmware came out of that loop and are
therefore not a valid fit. This delays each update by H samples, then:

  1. scores the resulting frozen w/b out-of-sample against persistence, and
  2. prints a paste-ready C++ constant block.

Run: python export_causal_weights.py
"""
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, ".")
from retrain_gas_index import (LAGS, LR, L2_LAMBDA, build, load, log, to_level,
                               train_molr)

H = 18          # the shipped horizon: 18 samples x 10 s = 3.0 min
FEATURE_NAMES = [
    "Gas_Index_pct_change_lag0_zscore",
    "Gas_Index_pct_change_lag1_zscore",
    "Gas_Index_pct_change_lag6_zscore",
    "Gas_Index_pct_change_lag18_zscore",
    "Temperature_zscore",
    "Humidity_zscore",
    "Hour_sin",
    "Hour_cos",
]


def rmse(a, b):
    return float(np.sqrt(np.mean((np.asarray(a) - np.asarray(b)) ** 2)))


def causal_online(X, delta, delay, n):
    """One pass, each weight update applied H samples after the target becomes known."""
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


def score(tag, w, b, X, y, y_fut, bounds, split):
    m = np.arange(split, len(y))
    m = m[~np.isnan(y_fut[m])]
    dh = X[m] @ w + b
    pers = rmse(y_fut[m] - y[m], 0.0)
    r = rmse(y_fut[m] - y[m], dh)
    lvl_a = to_level(y[m] + dh, bounds)
    lvl_t = to_level(y_fut[m], bounds)
    lvl_p = to_level(y[m], bounds)
    pa, ta = lvl_a >= 2, lvl_t >= 2
    tp = int(np.sum(pa & ta))
    out = {
        "rmse": round(r, 4),
        "persistence_rmse": round(pers, 4),
        "improvement_pct": round(100 * (pers - r) / pers, 2),
        "level_accuracy": round(float(np.mean(lvl_a == lvl_t)), 4),
        "persistence_level_accuracy": round(float(np.mean(lvl_p == lvl_t)), 4),
        "alarm_precision": round(tp / pa.sum(), 4) if pa.sum() else None,
        "alarm_recall": round(tp / ta.sum(), 4) if ta.sum() else None,
        "sum_abs_w": round(float(np.abs(w).sum()), 6),
        "bias": round(float(b), 6),
    }
    log(f"  {tag:<28} RMSE {r:.4f} vs persistence {pers:.4f} = {out['improvement_pct']:+6.2f}%   "
        f"level acc {out['level_accuracy']*100:6.2f}% (persistence {out['persistence_level_accuracy']*100:6.2f}%)   "
        f"P {out['alarm_precision']} R {out['alarm_recall']}   sum|w| {out['sum_abs_w']:.4f} b {b:+.6f}")
    return out


def cpp_block(w, b):
    lines = ["float w[8] = {"]
    for i, (v, name) in enumerate(zip(w, FEATURE_NAMES)):
        comma = "," if i < 7 else ""
        lines.append(f"     {v:>10.6f}f{comma} // w[{i:>2}]: {name}")
    lines.append("};")
    lines.append(f"float bias = {b:.6f}f; // he so lech b, fit causal (update delay {H} samples)")
    return "\n".join(lines)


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
    y_fut = np.full(n, np.nan)
    y_fut[:n - H] = y[H:]
    delta = y_fut - y
    split = n // 2

    log(f"\n===== causal re-fit, horizon t+{H} ({H*dt_s/60:.1f} min), {n:,} rows =====")
    log("  frozen weights scored out-of-sample on the last 50% of the file:")

    w_leak, b_leak, _dh_leak, _yf = train_molr(X, y, H)
    res_leak = score("leaky fit (currently flashed)", w_leak, b_leak, X, y, y_fut, bounds, split)

    _dh_c, w_c, b_c = causal_online(X, delta, H, n)
    res_causal = score(f"causal fit (update delay {H})", w_c, b_c, X, y, y_fut, bounds, split)
    res_zero = score("zero weights (persistence)", np.zeros(8), 0.0, X, y, y_fut, bounds, split)

    block = cpp_block(w_c, b_c)
    log("\n===== paste-ready block for ML_core1.ino =====\n" + block)

    Path("causal_weights.json").write_text(json.dumps({
        "horizon": f"t+{H}", "horizon_minutes": H * dt_s / 60, "lr": LR, "ridge": L2_LAMBDA,
        "update_delay_samples": H, "weights": [round(float(v), 6) for v in w_c],
        "bias": round(float(b_c), 6),
        "leaky_weights": [round(float(v), 6) for v in w_leak], "leaky_bias": round(float(b_leak), 6),
        "eval": {"causal": res_causal, "leaky": res_leak, "zero": res_zero},
    }, indent=1), encoding="utf8")
    log("\nwrote causal_weights.json")


if __name__ == "__main__":
    main()
