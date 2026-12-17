"""Test the hypothesis that BANG 10's weak MOLR result (+2.21%, losing to AR(1))
is caused by the formulation rather than by the data.

Same signal, same horizon, same online SGD settings, two targets:
  A) fit the ABSOLUTE value  y(t+h) directly        <- what BANG 10 appears to do
  B) fit the DELTA y(t+h)-y(t), then add y(t) back  <- what the firmware/notebook do

If B beats A by a wide margin, the report's small improvement is a code artefact.
"""
import sys

import numpy as np

sys.path.insert(0, ".")
from retrain_gas_index import log

LR, RIDGE = 0.001, 0.01
H = 6
BASE_WINDOW = 180
MEDIAN_WINDOW = 6


def rolling_mean(x, w):
    c = np.concatenate([[0.0], np.cumsum(x)])
    i = np.arange(len(x))
    lo = np.maximum(0, i - w + 1)
    return (c[i + 1] - c[lo]) / (i + 1 - lo)


def rolling_median(x, w):
    return np.array([np.median(x[max(0, i - w + 1):i + 1]) for i in range(len(x))])


def features(g, step):
    """8 features exactly as the firmware: gas z at lags 0/1/6/18, temp_z, humid_z, hour sin/cos."""
    z = (g - rolling_mean(g, BASE_WINDOW)) / (g.std() + 1e-8)
    cols = [z, np.roll(z, 1), np.roll(z, 6), np.roll(z, 18)]
    cols += [np.zeros(len(g))] * 2  # temp/humid placeholders filled by caller
    return np.column_stack(cols), z


def online_sgd(X, target, warm):
    w = np.zeros(X.shape[1])
    b = 0.0
    pred = np.zeros(len(target))
    for i in range(warm, len(X)):
        x = X[i]
        t = target[i]
        d = x @ w + b
        pred[i] = d
        e = d - t
        w -= LR * (e * x + RIDGE * w)
        b -= LR * e
    return pred, w, b


def rmse(a, b):
    return float(np.sqrt(np.mean((np.asarray(a) - np.asarray(b)) ** 2)))


def main():
    d = np.load("_cache_TD3.npz", allow_pickle=True)
    mq = np.stack([d["MQ2"], d["MQ3"], d["MQ4"]], 1)
    k = 3  # 10s -> 30s resample, the report's cadence
    raw = mq[:(len(mq) // k) * k].reshape(-1, k, 3).mean(1)
    cmin = np.minimum.accumulate(raw, 0)
    cmax = np.maximum.accumulate(raw, 0)
    gas = rolling_median(((raw - cmin) / (cmax - cmin + 0.01)).mean(1), MEDIAN_WINDOW)
    n = len(gas)
    log(f"series {n:,} samples at 30 s  gas range [{gas.min():.4f},{gas.max():.4f}]")

    z = (gas - rolling_mean(gas, BASE_WINDOW)) / (gas.std() + 1e-8)
    X = np.column_stack([z, np.roll(z, 1), np.roll(z, 6), np.roll(z, 18),
                         z * 0, z * 0, np.sin(2 * np.pi * np.arange(n) / 288),
                         np.cos(2 * np.pi * np.arange(n) / 288)])
    X[:18] = X[18]
    warm = BASE_WINDOW

    y_future = np.roll(gas, -H)
    y_future[-H:] = gas[-H - 1]
    delta = y_future - gas

    split = int(n * 0.5)
    base = rmse(y_future[split:], gas[split:])

    for name, target, rec in (("A: absolute y(t+6)", y_future, lambda p: p),
                              ("B: delta + y(t)", delta, lambda p: p + gas)):
        pred, w, b = online_sgd(X, target, warm)
        out = rec(pred)
        r = rmse(y_future[split:], out[split:])
        log(f"  {name:20s} RMSE {r:.6f}  improvement {100 * (base - r) / base:+.2f}%  "
            f"|w| sum {np.abs(w).sum():.4f}  bias {b:.4f}")
    log(f"  persistence RMSE {base:.6f} (evaluated on last 50%)")

    # batch least squares on the same features = the ceiling of a linear model
    A = np.column_stack([X, np.ones(n)])
    coef = np.linalg.lstsq(A[warm:], delta[warm:], rcond=None)[0]
    lin = X[split:] @ coef[:8] + coef[8] + gas[split:]
    log(f"  C: offline ridge-free LS on delta  RMSE {rmse(y_future[split:], lin):.6f}  "
        f"improvement {100 * (base - rmse(y_future[split:], lin)) / base:+.2f}%")


if __name__ == "__main__":
    main()
