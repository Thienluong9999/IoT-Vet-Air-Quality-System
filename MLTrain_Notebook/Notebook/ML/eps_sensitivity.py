"""How much does the firmware's ESP_VAL=0.01f distort gas_index_pct vs the notebook's EPS=1e-8?

gas_index baseline is ~0.065, so adding 0.01 to the denominator is not a rounding guard,
it is a ~15% scale change. This measures the effect on the K-Means boundaries.
"""

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans

HERE = Path = __import__("pathlib").Path(__file__).resolve().parent
CACHE = HERE / "_cache_TD3.npz"
MA_WINDOW = 360
Z_WINDOW = 360

a = np.load(CACHE)
# firmware: median-filter each MQ, average the clean values /4095, then median-filter that again
mq = pd.DataFrame({k: pd.Series(a[k]).rolling(5, min_periods=1).median()
                   for k in ("MQ2", "MQ3", "MQ4")}).mean(axis=1).values / 4095.0

med = pd.Series(mq).rolling(5, min_periods=1).median()
base = med.rolling(MA_WINDOW, min_periods=1).mean()


def bounds_for(eps):
    pct = ((med - base) / (base + eps) * 100.0).values
    c = np.sort(KMeans(n_clusters=4, random_state=42, n_init=10)
                .fit(pct.reshape(-1, 1)).cluster_centers_.flatten())
    b = [(c[i] + c[i + 1]) / 2 for i in range(3)]
    return pct, c, b, (float(np.nanmin(pct)), float(np.nanmax(pct)))


rows = {}
for eps in (1e-8, 0.01):
    rows[eps] = bounds_for(eps)

p1, c1, b1, r1 = rows[1e-8]
p2, c2, b2, r2 = rows[0.01]

print(f"gas_index baseline: median {base.median():.4f}  p5 {base.quantile(.05):.4f}  min {base.min():.4f}")
print(f"{'EPS':<10}{'range %':<20}{'centroids':<40}{'boundaries'}")
for eps, (p, c, b, r) in rows.items():
    print(f"{eps:<10.1e}{f'[{r[0]:.1f}, {r[1]:.1f}]':<20}"
          f"{np.array2string(c, precision=2, floatmode='fixed'):<40}"
          f"{np.array2string(np.array(b), precision=2, floatmode='fixed')}")

ratio = np.divide(p2, p1, out=np.full_like(p1, np.nan), where=np.abs(p1) > 1.0)
print(f"\ncompression of gas_index_pct with ESP_VAL=0.01: median ratio {np.nanmedian(ratio):.4f} "
      f"(1.000 = identical, 0.866 = 13% smaller)")
print(f"scale factor predicted by baseline: {base.median() / (base.median() + 0.01):.4f}")

# z-score denominator sensitivity
for eps in (1e-8, 0.01):
    pct = pd.Series((med - base) / (base + eps) * 100.0)
    roll = pct.rolling(Z_WINDOW, min_periods=1)
    sigma = roll.std().replace(0, 1e-8)
    print(f"\nEPS={eps:.1e}: sigma of gas_pct  median {sigma.median():.3f}  p5 {sigma.quantile(.05):.3f}"
          f"  -> ESP_VAL is {100 * 0.01 / sigma.median():.1f}% of median sigma in the z-score divisor")
