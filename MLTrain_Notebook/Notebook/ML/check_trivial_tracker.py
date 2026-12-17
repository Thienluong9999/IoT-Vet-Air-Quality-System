"""Control experiment: does the 8-feature MOLR beat a trivial adaptive tracker?

`check_online_gain_source.py` showed the whole +10.59% at t+18 comes from the
weights *adapting during* evaluation (freezing the bias costs nothing: +10.50%;
freezing the weights costs everything: -0.12%), and that no offline least-squares
fit on the same features beats persistence anywhere. That pattern is what a
high-variance stochastic tracker looks like, not a learned regression. So compare
the online SGD against predictors that use no sensor features at all:

  P0  0                          -> persistence
  P1  delta(i-18)                -> last observable delta (18-step stale)
  P2  EWMA(delta, span=M)        -> local mean of the delta, several memories
  and online SGD restricted to ONE feature (the stale delta, or the EWMA)
  versus the full 8-feature online SGD.

If P2 or the 1-feature online run reaches ~+10%, the "8 đặc trưng" contribute
nothing and the headline number is a tracking artefact.

Run: python check_trivial_tracker.py
"""
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, ".")
from retrain_gas_index import LAGS, build, load, log
from check_online_gain_source import run_online, rmse

H = 18


def main():
    df, dt_s = load()
    d, _gas = build(df)
    y = d["gas_pct"].values.astype(float)
    n = len(y)
    y_fut = np.full(n, np.nan)
    y_fut[:n - H] = y[H:]
    delta = y_fut - y

    X8 = np.column_stack([d["gas_z"].shift(l).fillna(0.0).values for l in LAGS]
                         + [d["Temperature_z"].values, d["Humidity_z"].values,
                            np.sin(2 * np.pi * d.Hour / 24), np.cos(2 * np.pi * d.Hour / 24)])

    # delta[i] is only observable at time i+H, so every causal predictor uses the
    # series shifted by H.
    stale = pd.Series(delta).shift(H).fillna(0.0).values
    ewmas = {M: pd.Series(delta).shift(H).ewm(span=M, adjust=False).mean().fillna(0.0).values
             for M in (5, 20, 100, 400, 1000, 3000)}

    split = n // 2
    m = np.arange(split, n)
    m = m[~np.isnan(delta[m])]
    pers = rmse(delta[m], 0.0)

    log(f"\n===== trivial causal trackers at t+{H}, eval half n={len(m):,}, persistence {pers:.4f} =====")
    r = rmse(delta[m], stale[m])
    log(f"  last observable delta(i-{H})        RMSE {r:.4f}  improvement {100*(pers-r)/pers:+6.2f}%")
    for M, e in ewmas.items():
        r = rmse(delta[m], e[m])
        log(f"  EWMA span {M:<5} ({M*H*dt_s/60:6.1f} min of history)  RMSE {r:.4f}  "
            f"improvement {100*(pers-r)/pers:+6.2f}%")

    log(f"\n===== online SGD (lr 0.001, ridge 0.01), same eval half =====")
    for tag, X in (("8 features (the MOLR)", X8),
                   ("1 feature: stale delta", stale.reshape(-1, 1)),
                   ("1 feature: EWMA span 100", ewmas[100].reshape(-1, 1)),
                   ("1 feature: EWMA span 400", ewmas[400].reshape(-1, 1))):
        dh, w, b = run_online(X, delta, True, True, n)
        r_on = rmse(delta[m], dh[m])
        r_st = rmse(delta[m], X[m] @ w + b)
        log(f"  {tag:<26} online {r_on:.4f} ({100*(pers-r_on)/pers:+6.2f}%)   "
            f"static frozen {r_st:.4f} ({100*(pers-r_st)/pers:+6.2f}%)   |w| {np.abs(w).sum():.4f}")

    # scale check: the online predictor's own magnitude vs the target's
    dh, w, b = run_online(X8, delta, True, True, n)
    log(f"\n  online prediction on eval half: std {dh[m].std():.4f}  target delta std {delta[m].std():.4f}  "
        f"corr {np.corrcoef(dh[m], delta[m])[0,1]:.4f}")
    log(f"  stale-delta predictor:          std {stale[m].std():.4f}  "
        f"corr {np.corrcoef(stale[m], delta[m])[0,1]:.4f}")
    log(f"  EWMA span 100 predictor:        std {ewmas[100][m].std():.4f}  "
        f"corr {np.corrcoef(ewmas[100][m], delta[m])[0,1]:.4f}")


if __name__ == "__main__":
    main()
