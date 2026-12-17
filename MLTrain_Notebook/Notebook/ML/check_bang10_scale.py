"""Bảng 10 in the report quotes RMSE 7.0360 (persistence) / 6.8575 (AR1) /
6.8808 (MOLR) for a model on the absolute Gas Index scaled to [0,1], horizon
t+6. That run was never committed, so reconstruct it here and ask: is 7.04 a
sensible persistence RMSE, and at which (scaling, cadence, horizon) does it
appear? If the number is reachable, the report's table is real."""
import sys

import numpy as np

sys.path.insert(0, ".")
from retrain_gas_index import log

CACHE = "_cache_TD3.npz"


def gas_index(d, mode):
    mq = np.stack([d["MQ2"], d["MQ3"], d["MQ4"]], 1)
    if mode == "div4095":
        return mq.mean(1) / 4095.0
    if mode == "global_minmax":
        return (mq - mq.min(0)) / (mq.max(0) - mq.min(0))
    if mode == "per_sensor_div_range":
        return (mq / mq.max(0)).mean(1)
    raise ValueError(mode)


def rmse(a, b):
    return float(np.sqrt(np.mean((np.asarray(a) - np.asarray(b)) ** 2)))


def main():
    d = np.load(CACHE, allow_pickle=True)
    for mode in ("div4095", "global_minmax", "per_sensor_div_range"):
        g = gas_index(d, mode)
        log(f"\n===== Gas Index scaling = {mode}  range [{g.min():.4f}, {g.max():.4f}] "
            f"std {g.std():.4f} =====")
        for step_s, label in ((10, "10s native"), (30, "30s resample"), (60, "60s resample")):
            k = step_s // 10
            y = g if k == 1 else g[:(len(g) // k) * k].reshape(-1, k).mean(1)
            for h in (5, 6, 18):
                if h >= len(y):
                    continue
                cur, fut = y[:-h], y[h:]
                base = rmse(fut, cur) * 100
                # AR(1) fitted batch on the first half, scored on the second half
                n = len(cur) // 2
                A = np.column_stack([cur[:n], np.ones(n)])
                coef, *_ = np.linalg.lstsq(A, fut[:n], rcond=None)
                ar = np.column_stack([cur[n:], np.ones(len(cur) - n)]) @ coef
                ar_rmse = rmse(fut[n:], ar) * 100
                base_half = rmse(fut[n:], cur[n:]) * 100
                log(f"  {label:13s} t+{h:<2d} ({h * step_s / 60:4.1f} min)  "
                    f"persistence {base:.4f}  AR1 {ar_rmse:.4f}  "
                    f"| on eval half: pers {base_half:.4f} AR1 {100 * (base_half - ar_rmse) / base_half:+.2f}%")


if __name__ == "__main__":
    main()
