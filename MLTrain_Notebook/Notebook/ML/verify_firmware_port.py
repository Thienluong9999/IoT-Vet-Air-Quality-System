"""Bit-for-bit check of the fixed ML_core1.ino against the pandas training pipeline.

Re-implements the firmware's exact semantics (circular buffers seeded at boot,
population std, double median filter, debounce n=2 / n=3) over the whole TD3
year, then compares against retrain_gas_index.py's vectorised pipeline.
"""

from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
a = np.load(HERE / "_cache_TD3.npz")

ESP_VAL = 1e-8          # as now defined in ML_core1.ino
BOUND = np.array([-1.8, 2.7, 19.8])
LAGS = [0, 1, 6, 18]
W = np.array([-0.183024, 0.090484, 0.048896, -0.009283,
              0.030031, 0.005378, 0.067828, 0.014810])
B = 0.033451
SKIP = 400              # discard the cold-start portion where the 360-windows are seeded


class Buf:
    """Literal mirror of SensorBuffer + calculateBaseline/calculateZscore, including
    the full 360-element rescan the C++ does on every sample."""

    __slots__ = ("raw", "med_h", "pct_h", "z_h", "last_pct")

    def __init__(self, init):
        self.raw = np.full(5, init, dtype=float)
        self.med_h = np.full(360, init, dtype=float)
        self.pct_h = np.zeros(360)
        self.z_h = np.zeros(360)
        self.last_pct = 0.0

    def process(self, v, idx):
        self.raw[:-1] = self.raw[1:]
        self.raw[4] = v
        med = float(np.partition(self.raw, 2)[2])

        self.med_h[idx] = med
        base = self.med_h.sum() / 360.0
        pct = (med - base) / (base + ESP_VAL) * 100.0
        self.last_pct = pct

        self.pct_h[idx] = pct
        mu = self.pct_h.sum() / 360.0
        sigma = float(np.sqrt(((self.pct_h - mu) ** 2).sum() / 360.0))   # ddof=0, as in C++
        self.z_h[idx] = (pct - mu) / (sigma + ESP_VAL)
        return med


class Deb:
    """applyDebounce(), starting from level 0 like the globals in ML_core1.ino."""

    def __init__(self):
        self.cur, self.pend, self.cnt = 0, 0, 0

    def __call__(self, raw, n):
        if raw == self.cur:
            self.cnt, self.pend = 0, raw
        elif raw == self.pend:
            self.cnt += 1
            if self.cnt >= n:
                self.cur, self.cnt = raw, 0
        else:
            self.pend, self.cnt = raw, 1
        return self.cur


mq2, mq3, mq4 = a["MQ2"], a["MQ3"], a["MQ4"]
tmp, hum = a["Temperature"], a["Humidity"]
n = len(mq2)

b2, b3, b4 = Buf(mq2[0]), Buf(mq3[0]), Buf(mq4[0])
bt, bh = Buf(tmp[0]), Buf(hum[0])
seed = (mq2[0] / 4095 + mq3[0] / 4095 + mq4[0] / 4095) / 3.0
bg = Buf(seed)

idx, dn, df = 0, Deb(), Deb()
gas_pct = np.empty(n)
lvl_raw = np.empty(n, dtype=int)
lvl_now = np.empty(n, dtype=int)
pred_pct = np.empty(n)
lvl_fut = np.empty(n, dtype=int)
final = np.empty(n, dtype=int)

for i in range(n):
    m2, m3, m4 = b2.process(mq2[i], idx), b3.process(mq3[i], idx), b4.process(mq4[i], idx)
    bt.process(tmp[i], idx)
    bh.process(hum[i], idx)
    bg.process((m2 + m3 + m4) / 3.0 / 4095.0, idx)

    gp = bg.last_pct
    gas_pct[i] = gp
    cur = int(np.searchsorted(BOUND, gp, side="right"))
    lvl_raw[i] = cur
    fnow = dn(cur, 2)
    lvl_now[i] = fnow

    # hour_sin/hour_cos = 0: the .npz cache carries no timestamps. Upper bound on
    # the omitted term is |w6| + |w7| = 0.083 pct-units vs a 1.39 forecast RMSE.
    X = np.array([bg.z_h[(idx - L + 360) % 360] for L in LAGS] + [bt.z_h[idx], bh.z_h[idx], 0.0, 0.0])
    p = gp + float(W @ X + B)
    pred_pct[i] = p
    f = df(int(np.searchsorted(BOUND, p, side="right")), 3)
    lvl_fut[i] = f
    final[i] = max(fnow, f)

    idx = (idx + 1) % 360

fw = pd.DataFrame({"gas_pct": gas_pct, "lvl_raw": lvl_raw, "lvl_now": lvl_now,
                   "pred_pct": pred_pct, "lvl_fut": lvl_fut, "final": final})


# ---------------- vectorised reference (retrain_gas_index.py semantics) ----------------
def pct_z(s):
    s = pd.Series(np.asarray(s, dtype=float))
    med = s.rolling(5, min_periods=1).median()
    base = med.rolling(360, min_periods=1).mean()
    pct = (med - base) / (base + ESP_VAL) * 100.0
    r = pct.rolling(360, min_periods=1)
    z = (pct - r.mean()) / r.std().replace(0, 1e-8)          # ddof=1
    return med, pct, z.fillna(0.0)


m2p, _, _ = pct_z(mq2)
m3p, _, _ = pct_z(mq3)
m4p, _, _ = pct_z(mq4)
_, gp_ref, gz_ref = pct_z((m2p + m3p + m4p) / 3.0 / 4095.0)
_, _, zt_ref = pct_z(tmp)
_, _, zh_ref = pct_z(hum)

sl = slice(SKIP, n)
d_pct = np.abs(fw.gas_pct.values[sl] - gp_ref.values[sl])
print(f"rows {n:,}  (cold-start {SKIP} dropped)")
print(f"gas_index_pct     max|diff| {d_pct.max():.6f}   p99 {np.percentile(d_pct, 99):.6f}")

Xref = np.column_stack([gz_ref.shift(L).fillna(0.0).values for L in LAGS]
                       + [zt_ref.values, zh_ref.values, np.zeros(n), np.zeros(n)])
pred_ref = gp_ref.values[sl] + (Xref[sl] @ W + B)
d_pred = np.abs(pred_pct[sl] - pred_ref)
print(f"pred_pct          max|diff| {d_pred.max():.4f}   p99 {np.percentile(d_pred, 99):.4f}"
      f"   (scale: std of delta = {np.std(np.diff(gp_ref.values)[sl]):.3f})")

lv_ref = np.digitize(gp_ref.values[sl], BOUND)
print(f"raw level         agree   {100*np.mean(fw.lvl_raw.values[sl] == lv_ref):.2f}%")

print("\n--- what the FIXED firmware now outputs over the TD3 year ---")
for col, lab in (("lvl_now", "current L (debounced)"), ("lvl_fut", "forecast L (debounced)"),
                 ("final", "final_alarm_level")):
    c = np.bincount(fw[col].values[sl], minlength=4)
    print(f"  {lab:<24} L0 {c[0]:>7,}  L1 {c[1]:>7,}  L2 {c[2]:>7,}  L3 {c[3]:>6,}"
          f"   -> L2+ {100*(c[2]+c[3])/c.sum():.2f}%")
print(f"  gas_pct range      [{fw.gas_pct.min():.1f}, {fw.gas_pct.max():.1f}]%")
print(f"  pred_pct range     [{fw.pred_pct.min():.1f}, {fw.pred_pct.max():.1f}]%")
print("  (old thresholds -13.1/33.1/176.9 on the same data: "
      f"L2+ {100*np.mean((gp_ref.values[sl] > 33.1)):.3f}%, L3 {int(np.sum(gp_ref.values[sl] > 176.9))} samples)")

flips_raw = int(np.sum(np.diff(fw.lvl_raw.values[sl]) != 0))
flips_filt = int(np.sum(np.diff(fw.lvl_now.values[sl]) != 0))
print(f"\ndebounce n=2: {flips_raw} raw flips -> {flips_filt} ({100*(1-flips_filt/flips_raw):.1f}% blocked)")
flips_f = int(np.sum(np.diff(fw.lvl_fut.values[sl]) != 0))
print(f"debounce n=3 forecast: {flips_f} flips")
