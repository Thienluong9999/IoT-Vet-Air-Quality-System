"""Check the two data claims in the NCKH report against TD3:
the sensor correlation matrix (r=0.769 / r~0.37) and the L2/L3 time-of-day
concentration (8h-10h, 14h-17h)."""
import sys
from collections import Counter

import numpy as np

sys.path.insert(0, ".")
from retrain_gas_index import build, fit_kmeans, load, log, to_level


def pearson(a, b):
    a = np.asarray(a, float)
    b = np.asarray(b, float)
    m = np.isfinite(a) & np.isfinite(b)
    return float(np.corrcoef(a[m], b[m])[0, 1])


def main():
    df, _dt = load()

    log("\n=== report claim: r(MQ3,MQ4)=0.769, r(MQ2,*)~0.37 ===")
    log("raw ADC          "
        f"r23={pearson(df.MQ2, df.MQ3):+.3f} "
        f"r24={pearson(df.MQ2, df.MQ4):+.3f} "
        f"r34={pearson(df.MQ3, df.MQ4):+.3f}")

    d, _ = build(df)
    log("gas-normalised   "
        f"r23={pearson(d.MQ2_median / 4095.0, d.MQ3_median / 4095.0):+.3f} "
        f"r24={pearson(d.MQ2_median / 4095.0, d.MQ4_median / 4095.0):+.3f} "
        f"r34={pearson(d.MQ3_median / 4095.0, d.MQ4_median / 4095.0):+.3f}")
    log("pct_change       "
        f"r23={pearson(d.MQ2_pct, d.MQ3_pct):+.3f} "
        f"r24={pearson(d.MQ2_pct, d.MQ4_pct):+.3f} "
        f"r34={pearson(d.MQ3_pct, d.MQ4_pct):+.3f}")
    log("z-score          "
        f"r23={pearson(d.MQ2_z, d.MQ3_z):+.3f} "
        f"r24={pearson(d.MQ2_z, d.MQ4_z):+.3f} "
        f"r34={pearson(d.MQ3_z, d.MQ4_z):+.3f}")

    log("\n=== report claim: L2/L3 cluster at 8h-10h and 14h-17h ===")
    y = d["gas_pct"].values
    centers, bounds, _lab, sil = fit_kmeans(d["gas_pct"])
    lvl = np.array([to_level(v, bounds) for v in y])
    hour = d["Hour"].values.astype(int)
    n = len(lvl)
    hi = lvl >= 2
    log(f"centroids={np.round(centers, 3).tolist()} bounds={np.round(bounds, 2).tolist()} "
        f"silhouette={sil:.4f}")
    log(f"L2+ samples: {hi.sum():,} / {n:,} = {100 * hi.mean():.2f}%")

    per_hour = Counter(hour[hi])
    all_hour = Counter(hour)
    log("\nhour   L2+   %ofL2+   %ofall   lift")
    for h in range(24):
        c = per_hour.get(h, 0)
        a = all_hour.get(h, 0)
        lift = (c / hi.sum()) / (a / n)
        log(f"{h:4d} {c:6d} {100 * c / hi.sum():8.2f}% {100 * a / n:8.2f}% {lift:7.2f}x")

    for name, m in [
        ("08-10", (hour >= 8) & (hour < 10)),
        ("14-17", (hour >= 14) & (hour < 17)),
        ("08-10 | 14-17", ((hour >= 8) & (hour < 10)) | ((hour >= 14) & (hour < 17))),
    ]:
        inside = hi[m].mean()
        outside = hi[~m].mean()
        log(f"{name:15s} {100 * m.mean():5.1f}% of samples | L2+ rate inside "
            f"{100 * inside:5.2f}% vs outside {100 * outside:5.2f}% | lift vs overall {inside / hi.mean():.2f}x")

    counts = np.array([per_hour.get(h, 0) for h in range(24)], float)
    counts /= counts.sum()
    log(f"\nL2+ hourly spread: max {100 * counts.max():.2f}% min {100 * counts.min():.2f}% "
        f"(uniform = {100 / 24:.2f}%)  top-4 hours hold {100 * np.sort(counts)[-4:].sum():.1f}% of L2+")
    log(f"L3-only hourly top-4: "
        f"{100 * np.sort(np.array([Counter(hour[lvl == 3]).get(h, 0) for h in range(24)], float))[-4:].sum() if (lvl == 3).sum() else 0:.1f}%")


if __name__ == "__main__":
    main()
