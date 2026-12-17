"""Implement the pipeline exactly as section 2.2.1 of the NCKH report describes
it (online min-max -> Gas Index -> rolling baseline of 180 cycles -> percent
change with eps=0.01 -> clamp [-100, +400]), at the report's own 30 s cadence,
and ask whether persistence RMSE lands on the 7.0360 of BANG 10.

If it does, the report's numbers are reproducible from its own description and
the missing script is the only problem. If it does not, the constants in the
text belong to a run nobody can re-run.
"""
import sys

import numpy as np

sys.path.insert(0, ".")
from retrain_gas_index import log

EPS = 0.01
MEDIAN_WINDOW = 6
BASE_WINDOW = 180
LO, HI = -100.0, 400.0


def rolling_median(x, w):
    out = np.empty(len(x))
    for i in range(len(x)):
        s = x[max(0, i - w + 1):i + 1]
        out[i] = np.median(s)
    return out


def rolling_mean(x, w):
    c = np.concatenate([[0.0], np.cumsum(x)])
    idx = np.arange(len(x))
    lo = np.maximum(0, idx - w + 1)
    return (c[idx + 1] - c[lo]) / (idx + 1 - lo)


def rmse(a, b):
    return float(np.sqrt(np.mean((np.asarray(a) - np.asarray(b)) ** 2)))


def main():
    d = np.load("_cache_TD3.npz", allow_pickle=True)
    mq = np.stack([d["MQ2"], d["MQ3"], d["MQ4"]], 1)

    for step_s in (10, 30, 60):
        k = step_s // 10
        raw = mq if k == 1 else mq[:(len(mq) // k) * k].reshape(-1, k, 3).mean(1)
        # (1) online / expanding min-max to [0,1]
        cmin = np.minimum.accumulate(raw, 0)
        cmax = np.maximum.accumulate(raw, 0)
        norm = (raw - cmin) / (cmax - cmin + EPS)
        gas = rolling_median(norm.mean(1), MEDIAN_WINDOW)
        base = rolling_mean(gas, BASE_WINDOW)
        pct = np.clip((gas - base) / (base + EPS) * 100.0, LO, HI)
        log(f"\n===== cadence {step_s}s  (median {MEDIAN_WINDOW}, baseline {BASE_WINDOW}, "
            f"eps {EPS}, clamp [{LO},{HI}]) =====")
        log(f"  gas index range [{gas.min():.4f},{gas.max():.4f}]  "
            f"pct range [{pct.min():.1f},{pct.max():.1f}] std {pct.std():.3f}")
        warm = BASE_WINDOW
        for h in (5, 6, 18):
            cur, fut = pct[warm:-h], pct[warm + h:]
            base_rmse = rmse(fut, cur)
            n = len(cur) // 2
            A = np.column_stack([cur[:n], np.ones(n)])
            coef = np.linalg.lstsq(A, fut[:n], rcond=None)[0]
            ar = np.column_stack([cur[n:], np.ones(len(cur) - n)]) @ coef
            log(f"  t+{h} ({h * step_s / 60:.1f} min)  persistence RMSE {base_rmse:.4f}  "
                f"AR1 {rmse(fut[n:], ar):.4f}  ({100 * (base_rmse - rmse(fut[n:], ar)) / base_rmse:+.2f}%)")
        # absolute index instead of pct, in percent-of-full-scale units
        for h in (5, 6, 18):
            cur, fut = gas[warm:-h] * 100, gas[warm + h:] * 100
            log(f"  absolute gas x100 t+{h}: persistence RMSE {rmse(fut, cur):.4f}")


if __name__ == "__main__":
    main()
