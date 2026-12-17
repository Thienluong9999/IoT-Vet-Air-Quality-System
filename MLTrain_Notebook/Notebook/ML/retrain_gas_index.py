"""Retrain MOLR + K-Means on the fused Gas_Index signal (firmware semantics).

Data: MLTrain_Notebook/datasets/train/TD3_ESP32_SMELL.xlsx only (~341k rows @ 10s).
Emits C++ constants for ML_core1.ino plus honest early-warning metrics.
"""

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import confusion_matrix, silhouette_score

ROOT = Path(__file__).resolve().parents[3]
XLSX = ROOT / "MLTrain_Notebook/datasets/train/TD3_ESP32_SMELL.xlsx"
OUT = Path(__file__).with_name("retrain_report.json")

MEDIAN_WINDOW = 5
MA_WINDOW = 360          # rolling baseline, in SAMPLES
Z_WINDOW = 360           # running z-score window, in SAMPLES
EPS = 1e-8               # notebook denominator epsilon
LAGS = [0, 1, 6, 18]
LR = 0.001
L2_LAMBDA = 0.01
RANDOM_STATE = 42
N_CONFIRM = 3
FULL_VERSION_HORIZONS = {"notebook_t5": 5, "readme_3min": 18, "firmware_t24_4min": 24}


def log(*a):
    print(*a, flush=True)


# ---------------------------------------------------------------- load
def load():
    t0 = time.time()
    raw = pd.read_excel(XLSX, sheet_name=0, header=None)
    hdr_row = None
    for i in range(min(15, len(raw))):
        vals = [str(v).strip().lower() for v in raw.iloc[i].tolist()]
        if any("date" in v for v in vals) and any("time" in v for v in vals):
            hdr_row = i
            break
    if hdr_row is None:
        sys.exit("header row not found")
    body = raw.iloc[hdr_row + 1:].copy()
    body.columns = range(raw.shape[1])

    date = pd.to_datetime(body[0], dayfirst=True, errors="coerce")
    # Column B arrives either as a datetime.time (styled xlsx) or as an Excel day fraction.
    as_clock = pd.to_timedelta(body[1].astype(str), errors="coerce")
    frac = pd.to_numeric(body[1], errors="coerce")
    as_frac = pd.to_timedelta((frac * 86400.0).round(), unit="s", errors="coerce")
    offset = as_clock.fillna(as_frac)
    log(f"time col: {int(as_clock.notna().sum()):,} clock-typed, {int(as_frac.notna().sum()):,} "
        f"day-fraction, {int(offset.isna().sum()):,} unparseable -> treated as midnight")
    ts = date + offset.fillna(pd.Timedelta(0))

    df = pd.DataFrame({
        "Timestamp": ts,
        "Temperature": pd.to_numeric(body[3], errors="coerce"),
        "Humidity": pd.to_numeric(body[4], errors="coerce"),
        "MQ2": pd.to_numeric(body[5], errors="coerce"),
        "MQ3": pd.to_numeric(body[6], errors="coerce"),
        "MQ4": pd.to_numeric(body[7], errors="coerce"),
    })
    df = df.dropna(subset=["Timestamp", "MQ2", "MQ3", "MQ4"])

    descending = int((df["Timestamp"].diff().dt.total_seconds() < 0).sum())
    dupes = int(df["Timestamp"].duplicated().sum())
    df = df.sort_values("Timestamp", kind="stable").drop_duplicates("Timestamp").reset_index(drop=True)
    log(f"chronological order: {descending:,} rows out of order ({100*descending/len(df):.3f}%), "
        f"{dupes:,} duplicate timestamps removed")

    gaps = df["Timestamp"].diff().dt.total_seconds().dropna()
    gaps = gaps[(gaps > 0) & (gaps < 600)]
    dt_s = float(gaps.median())
    if not np.isfinite(dt_s) or dt_s <= 0:
        log("!! could not derive cadence from timestamps, falling back to 10.0s")
        dt_s = 10.0
    log(f"loaded {len(df):,} rows  span {df.Timestamp.min()} -> {df.Timestamp.max()}")
    log(f"median sampling interval = {dt_s:.1f}s  ->  MA_WINDOW({MA_WINDOW}) = "
        f"{MA_WINDOW*dt_s/60:.1f} min,  lag18 = {18*dt_s/60:.1f} min")
    for h, steps in FULL_VERSION_HORIZONS.items():
        log(f"    {h:<20} {steps} steps = {steps*dt_s/60:.2f} min")
    log(f"range  MQ2[{df.MQ2.min():.0f},{df.MQ2.max():.0f}] "
        f"MQ3[{df.MQ3.min():.0f},{df.MQ3.max():.0f}] MQ4[{df.MQ4.min():.0f},{df.MQ4.max():.0f}] "
        f"Temp[{df.Temperature.min():.1f},{df.Temperature.max():.1f}] "
        f"Hum[{df.Humidity.min():.0f},{df.Humidity.max():.0f}]")
    return df, dt_s


# ------------------------------------------------------- preprocessing
def pct_and_z(s: pd.Series):
    """Median filter -> moving-average baseline -> detrend -> pct change -> running z-score."""
    med = s.rolling(MEDIAN_WINDOW, min_periods=1, center=False).median()
    base = med.rolling(MA_WINDOW, min_periods=1).mean()
    detrend = med - base
    pct = (detrend / (base + EPS)) * 100.0
    roll = pct.rolling(Z_WINDOW, min_periods=1)
    z = (pct - roll.mean()) / roll.std().replace(0, 1e-8)
    return med, base, pct, z.fillna(0.0)


def build(df):
    out = {"Hour": df["Timestamp"].dt.hour.astype(float)}
    for col in ["MQ2", "MQ3", "MQ4", "Temperature", "Humidity"]:
        med, _base, pct, z = pct_and_z(df[col].astype(float))
        out[f"{col}_median"] = med
        out[f"{col}_pct"] = pct
        out[f"{col}_z"] = z
    d = pd.DataFrame(out)

    # Gas_Index exactly as firmware: min-max each median-filtered ADC, average.
    gas_raw = (d.MQ2_median + d.MQ3_median + d.MQ4_median) / 3.0 / 4095.0
    _gmed, gbase, gpct, gz = pct_and_z(gas_raw)
    d["gas_index"] = gas_raw
    d["gas_baseline"] = gbase
    d["gas_pct"] = gpct
    d["gas_z"] = gz
    d["gas_pct_lag0"] = gpct
    log(f"gas_index range [{gas_raw.min():.4f},{gas_raw.max():.4f}] "
        f"baseline median {gbase.median():.4f}  |  gas_pct [{gpct.min():.1f},{gpct.max():.1f}]%")
    return d, gas_raw


# ------------------------------------------------------------- labels
def fit_kmeans(y, k=4):
    X = y.values.reshape(-1, 1)
    km = KMeans(n_clusters=k, random_state=RANDOM_STATE, n_init=10).fit(X)
    centers = np.sort(km.cluster_centers_.flatten())
    bounds = [(centers[i] + centers[i + 1]) / 2 for i in range(k - 1)]
    lab = np.digitize(X.ravel(), bounds)
    score = silhouette_score(X, lab, sample_size=5000, random_state=RANDOM_STATE)
    log("\n===== K-Means k=4 on gas_index_pct =====")
    for i, c in enumerate(centers):
        log(f"  L{i} centroid = {c:8.3f}%   samples = {int((lab == i).sum()):,}")
    log(f"  boundaries: L0<= {bounds[0]:.1f}% | L1 <= {bounds[1]:.1f}% | L2 <= {bounds[2]:.1f}% | L3 >")
    log(f"  silhouette = {score:.4f}  (firmware currently uses -13.1 / 33.1 / 176.9)")
    return centers, bounds, lab, float(score)


def to_level(v, bounds):
    return np.digitize(np.asarray(v, dtype=float), bounds)


def debounce(raw, n_confirm=N_CONFIRM):
    out = np.empty(len(raw), dtype=int)
    cur = int(raw[0])
    pend, cnt = cur, 0
    for i, r in enumerate(raw):
        r = int(r)
        if r == cur:
            cnt, pend = 0, r
        elif r == pend:
            cnt += 1
            if cnt >= n_confirm:
                cur, cnt = r, 0
        else:
            pend, cnt = r, 1
        out[i] = cur
    return out


# --------------------------------------------------------------- model
def train_molr(X, y_current, steps):
    """Online SGD on the delta y[t+steps] - y[t]; returns (w, b) and delta predictions."""
    n = len(X)
    y_future = np.full(n, np.nan)
    y_future[: n - steps] = y_current[steps:]
    w = np.zeros(X.shape[1])
    b = 0.0
    d_hat = np.zeros(n)
    for i in range(n):
        if np.isnan(y_future[i]):
            break
        xi = X[i]
        target = y_future[i] - y_current[i]
        pred = w @ xi + b
        d_hat[i] = pred
        err = pred - target
        w -= LR * (err * xi + L2_LAMBDA * w)
        b -= LR * err
    return w, b, d_hat, y_future


def evaluate(name, w, b, d_hat, y_current, y_future, X, bounds, dt_s, split):
    m = np.arange(split, len(X))
    m = m[~np.isnan(y_future[m])]
    yc, yf, dh = y_current[m], y_future[m], d_hat[m]

    fixed = yc + dh                 # what the notebook does
    buggy = dh                       # what ML_core1.ino currently does

    rmse = lambda p: float(np.sqrt(np.mean((yf - p) ** 2)))
    res = {
        "n_eval": int(len(m)),
        "rmse_persistence": rmse(yc),
        "rmse_molr_fixed": rmse(fixed),
        "improvement_pct": round((rmse(yc) - rmse(fixed)) / rmse(yc) * 100, 2),
        "delta_rmse": round(rmse(yc) - rmse(fixed), 4),
        "fixed_min_max": [round(float(fixed.min()), 1), round(float(fixed.max()), 1)],
        "buggy_min_max": [round(float(buggy.min()), 1), round(float(buggy.max()), 1)],
    }

    # level distribution: buggy output fed through the percentage thresholds
    lf, lb = to_level(fixed, bounds), to_level(buggy, bounds)
    act = to_level(yc, bounds)
    res["level_dist_fixed"] = [int((lf == i).sum()) for i in range(4)]
    res["level_dist_buggy"] = [int((lb == i).sum()) for i in range(4)]
    res["level_dist_actual_now"] = [int((act == i).sum()) for i in range(4)]

    # the real question: does predicted level match the ACTUAL level H later?
    fut_lvl = to_level(yf, bounds)
    cm = confusion_matrix(fut_lvl, lf, labels=[0, 1, 2, 3])
    res["confusion_actual_tH_rows__pred_cols"] = cm.tolist()
    res["level_accuracy"] = round(float(np.mean(fut_lvl == lf)), 4)

    for tag, pl in (("fixed", lf), ("buggy", lb)):
        pred_alarm = pl >= 2
        true_alarm = fut_lvl >= 2
        tp = int(np.sum(pred_alarm & true_alarm))
        res[f"{tag}_alarm"] = {
            "n_pred_alarms": int(pred_alarm.sum()),
            "n_true_events": int(true_alarm.sum()),
            "precision": round(tp / pred_alarm.sum(), 4) if pred_alarm.sum() else None,
            "recall": round(tp / true_alarm.sum(), 4) if true_alarm.sum() else None,
        }
    return res, dict(idx=m, fixed=fixed, buggy=buggy, fut_lvl=fut_lvl, act_lvl=act, lf=lf)


def lead_time(dt_s, y_current, d_hat, y_future, bounds, split, max_back_min=10):
    """For each L2+ onset of the ACTUAL level at t+H, how far ahead did the fixed model warn?"""
    n = len(y_current)
    ok = ~np.isnan(y_future)
    lvl_fut = np.full(n, -1, dtype=int)
    lvl_fut[ok] = to_level(y_future[ok], bounds)
    pred_alarm = to_level(y_current + d_hat, bounds) >= 2

    onsets = [i for i in range(max(split, 1), n)
              if lvl_fut[i] >= 2 and lvl_fut[i - 1] >= 0 and lvl_fut[i - 1] < 2]

    max_back = int(max_back_min * 60 / dt_s)
    leads, missed = [], 0
    for o in onsets:
        lo = max(split, o - max_back)
        window = pred_alarm[lo:o + 1]
        if window.size == 0 or not window.any():
            missed += 1
            continue
        leads.append((o - (lo + int(np.argmax(window)))) * dt_s)
    return {
        "n_L2_onsets": len(onsets),
        "n_missed": missed,
        "detected_pct": round(100 * len(leads) / len(onsets), 1) if onsets else None,
        "median_lead_s": float(np.median(leads)) if leads else None,
        "p25_lead_s": float(np.percentile(leads, 25)) if leads else None,
        "p75_lead_s": float(np.percentile(leads, 75)) if leads else None,
    }


# ------------------------------------------------------------------ run
def main():
    df, dt_s = load()
    d, gas_raw = build(df)

    centers, bounds, lab, sil = fit_kmeans(d["gas_pct"])
    d["pollution_level"] = lab
    d["level_debounced"] = debounce(lab)

    flips_raw = int(np.sum(lab[1:] != lab[:-1]))
    flips_filt = int(np.sum(d.level_debounced.values[1:] != d.level_debounced.values[:-1]))
    log(f"\ndebounce: {flips_raw} raw level flips -> {flips_filt} after filter "
        f"(blocked {flips_raw - flips_filt}, {100*(flips_raw-flips_filt)/flips_raw:.1f}%)")

    # feature matrix exactly matching ML_core1.ino extractFeature()
    feats = [f"Gas_pct_lag{l}" for l in LAGS] + ["temp_z", "humid_z", "Hour_sin", "Hour_cos"]
    X = np.column_stack([d["gas_z"].shift(l).fillna(0.0).values for l in LAGS]
                        + [d["Temperature_z"].values, d["Humidity_z"].values,
                           np.sin(2 * np.pi * d.Hour / 24), np.cos(2 * np.pi * d.Hour / 24)])
    log(f"feature matrix {X.shape}  cols={feats}")

    y_current = d["gas_pct"].values.astype(float)
    split = int(len(X) * 0.5)
    report = {"cadence_s": dt_s, "kmeans_centers_pct": [round(float(c), 3) for c in centers],
              "kmeans_bounds_pct": [round(float(b), 2) for b in bounds], "silhouette": round(sil, 4),
              "debounce": {"raw_flips": flips_raw, "filtered_flips": flips_filt},
              "n_rows": int(len(df)), "models": {}, "weights": {}}

    for name, steps in FULL_VERSION_HORIZONS.items():
        w, b, d_hat, y_fut = train_molr(X, y_current, steps)
        res, arr = evaluate(f"{name} ({steps*dt_s/60:.1f}min)", w, b, d_hat, y_current,
                            y_fut, X, bounds, dt_s, split)
        res["horizon_minutes"] = round(steps * dt_s / 60, 2)
        log(f"\n===== {name}: {steps} steps = {steps*dt_s/60:.1f} min ahead =====")
        for k in ("rmse_persistence", "rmse_molr_fixed", "improvement_pct", "level_accuracy",
                  "level_dist_actual_now", "level_dist_fixed", "level_dist_buggy",
                  "fixed_min_max", "buggy_min_max", "fixed_alarm", "buggy_alarm",
                  "confusion_actual_tH_rows__pred_cols"):
            log(f"  {k:<36} {res[k]}")
        res["lead_time"] = lead_time(dt_s, y_current, d_hat, y_fut, bounds, split)
        log(f"  {'lead_time':<36} {res['lead_time']}")
        report["models"][name] = res
        report["weights"][name] = {"w": [round(float(v), 6) for v in w], "bias": round(float(b), 6)}

    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    log(f"\nwrote {OUT}")

    best = max(report["models"], key=lambda k: report["models"][k]["improvement_pct"])
    log(f"best by RMSE improvement: {best}")
    w = report["weights"][best]
    log("\n// ---- paste into ML_core1.ino ----")
    log("float w[8] = {" + ", ".join(f"{v}f" for v in w["w"]) + "};")
    log(f"float bias = {w['bias']}f;")
    log(f"// K-Means bounds (gas_index_pct): {bounds[0]:.1f} / {bounds[1]:.1f} / {bounds[2]:.1f}")


if __name__ == "__main__":
    main()
