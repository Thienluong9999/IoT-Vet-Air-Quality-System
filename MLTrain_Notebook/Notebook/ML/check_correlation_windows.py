"""Which window and which preprocessing stage reproduce the report's
`corelation matrix.png` (MQ2-MQ3 0.376, MQ2-MQ4 0.373, MQ3-MQ4 0.769)?

`audit_dataset.py` sliced "first 30 days" as the first 30*86400/dt_s ROWS, which
in a file made of 14 disconnected blocks is really Jan 9 -> about Sep 22. So the
reconciliation quoted in README ("0.390 / 0.377 / 0.817 for TD3's first ~30 days")
was measured on a mislabelled window. This script slices by TIMESTAMP and by
contiguous block instead, and repeats the correlation at four preprocessing
stages and two cadences.

Run: python check_correlation_windows.py
"""
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, ".")
from retrain_gas_index import MEDIAN_WINDOW, load, log


def r3(a, b, c):
    m = np.corrcoef(np.stack([a, b, c]))
    return m[0, 1], m[0, 2], m[1, 2]


def stages(mq, eps=0.01, median=False, minmax=False):
    """mq is (n,3). Returns dict stage -> (n,3) as the report / firmware would see it."""
    out = {}
    x = mq.copy()
    if median:
        x = np.stack([pd.Series(x[:, k]).rolling(MEDIAN_WINDOW, min_periods=1).median().values
                      for k in range(3)], 1)
    out["raw ADC"] = x
    out["/4095"] = x / 4095.0
    cmin = np.minimum.accumulate(x, 0)
    cmax = np.maximum.accumulate(x, 0)
    out["online min-max (report)"] = (x - cmin) / (cmax - cmin + eps)
    out["global min-max"] = (x - x.min(0)) / (x.max(0) - x.min(0))
    # percent-change stage, as the preprocessing chain produces it
    med = np.stack([pd.Series(x[:, k]).rolling(MEDIAN_WINDOW, min_periods=1).median().values
                    for k in range(3)], 1)
    base = np.stack([pd.Series(med[:, k]).rolling(180, min_periods=1).mean().values
                     for k in range(3)], 1)
    out["pct change (base 180)"] = (med - base) / (base + eps) * 100.0
    return out


def report(tag, mq):
    if len(mq) < 100:
        return
    for median in (False, True):
        pre = "[median5] " if median else ""
        for stage, x in stages(mq, median=median).items():
            a, b, c = r3(x[:, 0], x[:, 1], x[:, 2])
            flag = ("   <-- close to 0.376/0.373/0.769"
                    if abs(c - 0.769) < 0.04 and abs(a - 0.376) < 0.07 else "")
            log(f"    {pre}{stage:<22} r(MQ2,MQ3)={a:+.3f}  r(MQ2,MQ4)={b:+.3f}  "
                f"r(MQ3,MQ4)={c:+.3f}  n={len(x):,}{flag}")


def main():
    df, dt_s = load()
    ts = df["Timestamp"]
    mq = df[["MQ2", "MQ3", "MQ4"]].values.astype(float)

    log("\n===== whole file =====")
    report("all", mq)

    g = ts.diff().dt.total_seconds().values
    brk = np.flatnonzero(np.nan_to_num(g, nan=0.0) > 86400)
    starts = np.concatenate([[0], brk + 1])
    ends = np.concatenate([brk, [len(ts)]])
    log("\n===== per contiguous block =====")
    for s, e in zip(starts, ends):
        log(f"  --- {ts.iloc[s]} -> {ts.iloc[e-1]}  ({e-s:,} rows) ---")
        report("blk", mq[s:e])

    log("\n===== calendar windows from the true start =====")
    t0 = ts.iloc[0]
    for days in (2, 7, 30, 60, 120):
        m = (ts < t0 + pd.Timedelta(days=days)).values
        log(f"  --- first {days} calendar days: {int(m.sum()):,} rows ---")
        report("cal", mq[m])

    log("\n===== 30 s resample of the September block (the report's cadence) =====")
    i = int(np.argmax(ends - starts))
    s, e = int(starts[i]), int(ends[i])
    blk = mq[s:e]
    k = 3
    report("sep30", blk[:(len(blk) // k) * k].reshape(-1, k, 3).mean(1))


if __name__ == "__main__":
    main()
