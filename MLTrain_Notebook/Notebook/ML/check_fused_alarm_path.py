"""Does the firmware's fused alarm path beat the current-level path?

`ML_core1.ino:340` does `final_alarm_level = max(final_state_now, final_state_future)`,
i.e. it lets the MOLR forecast RAISE the alarm level. Given that the frozen weights
score -0.12% against persistence (export_causal_weights.py), that max() can only add
alarms unless the forecast carries real information. Measure it:

  A. current level only      (debounce n=2 on gas_index_pct)
  B. forecast level only     (debounce n=3 on gas_index_pct + w.x + b)
  C. max(A, B)               (what the device actually emits)

scored against the ACTUAL level at t and at t+18, plus how often C differs from A.

Run: python check_fused_alarm_path.py
"""
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, ".")
from retrain_gas_index import LAGS, build, debounce, load, log, to_level

H = 18


def prf(pred_lvl, true_lvl):
    p, t = pred_lvl >= 2, true_lvl >= 2
    tp = int(np.sum(p & t))
    prec = tp / p.sum() if p.sum() else float("nan")
    rec = tp / t.sum() if t.sum() else float("nan")
    f1 = 2 * prec * rec / (prec + rec) if p.sum() and t.sum() and (prec + rec) else float("nan")
    return float(np.mean(pred_lvl == true_lvl)), prec, rec, f1, int(p.sum())


def main():
    df, dt_s = load()
    d, _gas = build(df)
    rep = json.loads(Path("retrain_report.json").read_text(encoding="utf8"))
    bounds = rep["kmeans_bounds_pct"]
    w = np.array(rep["weights"]["readme_3min"]["w"], dtype=float)
    b = float(rep["weights"]["readme_3min"]["bias"])
    log(f"\nfrozen firmware weights: sum|w| {np.abs(w).sum():.4f}  bias {b:+.6f}  bounds {bounds}")

    y = d["gas_pct"].values.astype(float)
    n = len(y)
    X = np.column_stack([d["gas_z"].shift(l).fillna(0.0).values for l in LAGS]
                        + [d["Temperature_z"].values, d["Humidity_z"].values,
                           np.sin(2 * np.pi * d.Hour / 24), np.cos(2 * np.pi * d.Hour / 24)])
    delta = X @ w + b
    pred_pct = y + delta

    # exactly what runMachineLearning() does, in the same order
    cur_lvl = debounce(to_level(y, bounds), 2)
    pred_lvl = debounce(to_level(pred_pct, bounds), 3)
    fused = np.maximum(cur_lvl, pred_lvl)

    split = n // 2
    y_fut = np.full(n, np.nan)
    y_fut[:n - H] = y[H:]
    m = np.arange(split, n - H)

    log(f"\ndelta = w.x + b over the eval half: std {delta[m].std():.4f}  "
        f"min {delta[m].min():+.3f}  max {delta[m].max():+.3f}  "
        f"gas_pct std {y[m].std():.3f}")
    raised = int(np.sum(fused[m] > cur_lvl[m]))
    lowered = int(np.sum(fused[m] < cur_lvl[m]))
    log(f"max() changes the output on {raised:,} of {len(m):,} samples ({100*raised/len(m):.3f}%)  "
        f"lowered {lowered:,}")

    for target_tag, target in (("ACTUAL level at t (now)", np.nan_to_num(y[m], nan=0.0)),
                               (f"ACTUAL level at t+{H} (3 min ahead)", y_fut[m])):
        if np.isnan(target).any():
            continue
        tgt_lvl = to_level(target, bounds)
        log(f"\n===== scored against {target_tag} =====")
        for tag, path in (("A current level only", cur_lvl[m]),
                          ("B forecast level only", pred_lvl[m]),
                          ("C max(A,B) = firmware", fused[m])):
            acc, prec, rec, f1, nalarm = prf(path, tgt_lvl)
            log(f"  {tag:<24} level acc {acc*100:6.2f}%   L2+ P {prec:.4f} R {rec:.4f} F1 {f1:.4f}   "
                f"alarms raised {nalarm:>6,}")

    log("\n===== level distribution over the whole file =====")
    for tag, path in (("raw current (no debounce)", to_level(y, bounds)),
                      ("A current, debounce 2", cur_lvl),
                      ("B forecast, debounce 3", pred_lvl),
                      ("C max(A,B)", fused)):
        c = np.bincount(path, minlength=4)
        log(f"  {tag:<28} " + "  ".join(f"L{i} {100*c[i]/n:6.3f}%" for i in range(4))
            + f"   L2+ {100*(c[2]+c[3])/n:6.3f}%")


if __name__ == "__main__":
    main()
