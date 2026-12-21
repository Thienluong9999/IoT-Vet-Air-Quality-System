IoT Vet Air Quality System

An IoT-based real-time air quality monitoring and early-warning system for veterinary clinics and livestock housing, built with an ESP32 dual-core firmware, a React + Node.js (SQLite) dashboard, and an on-device machine-learning pipeline.

**OVERVIEW**

    Air quality in veterinary facilities is heavily affected by waste odor and the chemicals used in treatment, which raises the risk of respiratory infection in both animals and staff. Most sites still judge pollution by human nose — a method that fails once people adapt to a smell — or by ventilation on a fixed schedule. This project builds a monitoring station on an ESP32 with gas, temperature and humidity sensors that continuously assesses the environment and warns before an odor event develops.

    Rather than hard-coding warning thresholds, which drift with sensor aging and humidity, the firmware denoises each channel on-device (median filter → moving-average baseline → detrend → percentage change → running z-score), fuses the three gas sensors into a single Gas Index, and lets K-Means (k=4) define the four pollution levels from the data itself. An online Multivariate Online Linear Regression (MOLR) model then forecasts the Gas Index three minutes ahead. Both models run entirely on the microcontroller; no inference server is involved.

    On the training set (TD3: 341,670 samples at a 10 s cadence, timestamped across 2024-01-09 to 2024-12-09 but containing only 39.5 days of actual recording — 14 contiguous blocks, the largest being 2024-09-13 to 09-30 with 43.6% of all rows) the forecast does **not** beat persistence. It was reported as improving RMSE by 10.6% at the three-minute horizon; that number came from a training loop that updates its weights using a target which needs H-1 future samples. Delay the update by H samples to make it causal and the same model is 7.3% *worse* than copying the current reading, at every horizon. What does hold up is the current-state pipeline: denoising, Gas Index fusion, K-Means levels and debounce, ported to C++ exactly. See Measured Results for the measurements and Known Issues for what needs fixing.

**System Architecture**

Interactive architecture diagram: [docs/Project_structure.html](docs/Project_structure.html)

    ESP32 (2 cores, FreeRTOS)
      core 1 — loop(), one sample every 10 s
        DHT11 (GPIO5) + MQ2/MQ3/MQ4 (GPIO33/34/35), raw 12-bit ADC
        median filter → MA(360) baseline → detrend → gas_index_pct → z-score
        K-Means thresholds        -> cur_alarm_level   (L0..L3)
        MOLR forecast (t+18)      -> pred_alarm_level  (L0..L3)
        debounce                  -> final_alarm_level
      core 0 — TaskCloud, one HTTPS GET every 15 s
        HTTPS GET -> Google Apps Script Web App -> Google Sheet row

    Google Sheet (one tab per month)
      -> Backend poller (every 4 s; CSV export, tail 200 KB, inserts rows newer
         than the last stored timestamp — only while Live Stream is ON)
      -> SQLite (WAL)  -> REST + Server-Sent Events
      -> React dashboard (auto-follows the newest monthly tab)

Note on ingest: the ESP32 never talks to the Node backend directly. The Google Sheet is the only data path, so the dashboard stays live even when the server and the device are not reachable to each other. There is no `POST /api/sensor-data` route.

**Project Structure**

    IoT_Vet_Air_Quality_System/
    ├── Dashboard/               # React frontend + Express backend
    │   ├── Backend/             # server.js (REST + SSE), db.js, seedGoogleSheets.js
    │   ├── database/            # SQLite database (database.sqlite)
    │   └── src/                 # Frontend source (App.jsx, components/, services/)
    ├── Firmware_esp32/          # ESP32 Arduino firmware & hardware schematics
    │   ├── firmware/Full_version/            # Current: .ino + ML_core1.ino + cloud_core0.ino
    │   └── firmware/firmware_with_think_speak/  # Legacy ThingSpeak build (delay(5000) + blocking upload)
    ├── MLTrain_Notebook/
    │   ├── datasets/            # train/TD3, validation+test/TD1 (xlsx, 10 s cadence)
    │   └── Notebook/ML/         # MLEsp32.ipynb + retrain/verification scripts
    └── docs/                    # Reports, slides, architecture HTML

**Tech Stack**

Hardware / Firmware: ESP32 (dual-core), DHT11, MQ-2 / MQ-3 / MQ-4 (raw ADC, no ppm conversion), Arduino C++, FreeRTOS dual-core, WiFiManager, NTP.
Machine Learning: Python, NumPy, pandas, scikit-learn. K-Means (k=4) for level boundaries and an online (SGD) multivariate linear regression forecasting the Gas Index delta. Models are trained offline and exported as 8 float weights + 3 thresholds; inference is hand-written C++ on the ESP32.
Backend: Node.js, Express, better-sqlite3 (WAL), PapaParse, Server-Sent Events.
Frontend: React 18, Vite, Tailwind CSS, Recharts, Lucide Icons.

**The Model**

Gas Index fusion (early fusion, on median-filtered ADC values):

    gas_index = (mq2/4095 + mq3/4095 + mq4/4095) / 3

Per-channel preprocessing, repeated for each MQ, temperature and humidity, and again for the fused Gas Index:

    median filter (window 5) -> MA baseline (window 360) -> detrend
      -> gas_index_pct = (median - baseline) / (baseline + EPS) * 100
      -> running z-score (window 360)

Both windows are in *samples*, not seconds: at the 10 s cadence the training data has, window 5 is 50 s and window 360 is 60 min. Change the sampling period and every one of those constants silently changes meaning.

For the first 360 samples the baseline averages only the slots that already hold a real reading (`min(n, 360)` as the divisor), which is what pandas `min_periods=1` does. The firmware used to divide by a fixed 360 while the buffer was still seeded with the boot reading, so for the first hour the "baseline" was mostly whatever the sensor happened to be showing when power was applied. Measured on 2026-12-17: a board booted at 0.2833 into a room at 0.2458 sat at **-3.6 %** at rest, which raised the L2 trigger from a real +1.5 % to a real **+5.74 %**.

Pollution levels come from K-Means (k=4) fitted to `gas_index_pct`, with each boundary set to the midpoint of two adjacent centroids. The L1/L2 boundary was then **lowered from 2.68 % to 1.50 % on 2026-12-17** (decision recorded in `retrain_report.json` → `deployed_bounds_pct` / `deployed_bounds_note`, mirrored by `ALARM_BOUND_*` in `ML_core1.ino` and `GAS_LEVEL_BOUNDS_PCT` in the dashboard):

    L0 safe        <= -1.8 %
    L1 normal      -1.8 % .. 1.5 %
    L2 high        1.5 % .. 19.8 %
    L3 critical    > 19.8 %

Why the threshold and not the model: the early warning this device actually has comes from the *current-level* branch catching a rise part-way up the slope, not from MOLR (see below — the forecast branch almost never exceeds the current level). Because the signal is a deviation from a trailing baseline, the device fires before the concentration finishes rising, so the threshold is the knob that buys lead time. Measured on TD3 against a synthetic +3 % over 60 min ramp:

| L1/L2 bound | minutes/day at L2+ | ramps detected | median alarm at |
|---|---|---|---|
| 2.68 % | 71 | 33.7 % | minute 40 of 60 |
| **1.50 %** | **161** | **80.7 %** | **minute 26 of 60** |
| 1.00 % | 234 | 94.0 % | — |
| 0.50 % | 377 | 97.9 % | — |

1.50 is the knee: the next step down costs another 73 min/day for only +13 pp. Three alternative alarm statistics were measured and **rejected** because they lost at a matched alarm budget (each given its own p95.1 so all four sit at 4.91 % L2+): per-sensor max fusion (32.5 % → 25.8 % detection), a rolling-minimum baseline (→ 23.2 %), and the combination (→ 19.3 %). Peak-hold was also tried and went nowhere: at a fixed alarm budget the bound rises by exactly as much as the peak-hold helps.

These boundaries are relative to *this device's own historical distribution*, not an absolute concentration limit. There is no calibration gas, so no ppm claim is available.

MOLR has 8 features — the Gas Index z-score at lags 0/1/6/18, temperature z-score, humidity z-score, and sine/cosine of the hour — and is fitted by online SGD (lr = 0.001, ridge 0.01) on the *delta* `y(t+18) - y(t)`:

    forecast_pct = gas_index_pct + dot(w, features) + bias

The `+ gas_index_pct` term is required. Omitting it turns an absolute-level output into a small delta, which collapses almost every reading into L1 (Measured Results, "delta-only" row).

**Measured Results**

TD3, scored on the last 50% of the file (170,817 samples). Reproduce with `python check_causal_metrics.py` (writes `causal_metrics.json`); the dataset audit is `python audit_dataset.py`; the leak itself is `python check_causal_online.py`.

The committed training loop (`train_molr()` in `retrain_gas_index.py`, and the identical Phase-4 loop in `MLEsp32.ipynb`) updates the weights at step *i* with the target `y(i+H) - y(i)`. That target requires `y(i+H)`, so the weights used to score step *i+1* have already been shown H-1 of the H future steps they are asked to predict — 170 s of a 180 s horizon. Measured on TD3: `corr(delta_i, delta_(i-1)) = 0.961`, falling to 0.903 at lag 2, 0.720 at lag 5 and **-0.015 at lag 17 = H-1**, exactly the leak window. Delaying each update by H samples makes the learner causal, and the sign flips at every horizon.

RMSE of the delta, eval half:

| Horizon | persistence | leaky loop (as committed) | causal loop (update delayed H) | frozen w/b (what the firmware runs) |
|---|---|---|---|---|
| 50 s (t+5) | 0.8490 | 0.8005 (+5.7%) | 0.9104 (**-7.2%**) | 0.8541 (-0.6%) |
| **3 min (t+18)** | **1.5602** | **1.3949 (+10.6%)** | **1.6745 (-7.3%)** | **1.5620 (-0.1%)** |
| 4 min (t+24) | 1.7809 | 1.5519 (+12.9%) | 1.9092 (**-7.2%**) | 1.7809 (0.0%) |

Prediction-vs-target correlation collapses from 0.449 to 0.060 once the leak is removed. The classification metrics show the same thing, and persistence — the baseline that was never printed alongside them — wins:

| t+18 | Level accuracy | Alarm precision | Alarm recall | L2+ onsets flagged early | Median lead |
|---|---|---|---|---|---|
| persistence (copy the current level) | **94.63%** | **0.777** | **0.777** | 38.8% of 170 | **565 s** |
| leaky loop | 94.20% | 0.780 | 0.791 | 42.9% | 520 s |
| causal loop | 93.38% | 0.741 | 0.761 | 41.8% | 510 s |
| frozen w/b (firmware) | 94.51% | 0.778 | 0.774 | 37.1% | 570 s |

The previously published "94.2% level accuracy, 78% precision, 79% recall, 42.9% of onsets anticipated 520 s ahead" therefore describes a forecast *worse* than doing nothing, and the lead times are capped by the 600 s look-back (p75 = 600 s for every variant, including persistence). On this dataset these 8 features carry no measurable linear information about the Gas Index delta at 3 minutes.

Three independent checks agree. Offline least squares fitted out-of-sample never beats persistence: +0.37% (first half → second half), -0.17% / -4.17% / -1.40% (fit the previous 100k / 30k / 10k, score the next), -0.23% fitted and scored inside the single contiguous Sep 13-30 block. Trivial causal trackers lose as well: the last observable delta -47.6%, an EWMA of the H-shifted delta from -43.3% (span 5) to -0.5% (span 3000). And the adaptive bias is not the mechanism — freezing `b` at 0 keeps +10.5% of the leaky run, while adapting only `b` with `w` pinned at 0 gives -0.01%.

`ML_core1.ino:15,25` declares `float w[8]` and `float bias` at file scope with no runtime update anywhere, so the device runs the frozen variant — indistinguishable from persistence. The firmware was never overclaiming; only the offline evaluation was. Re-fitting with the update delayed by H produces **identical constants** (Σ|w| = 0.4497, bias = +0.033451 either way, both scoring −0.12 %), because the two loops apply the same update sequence and differ only over the last H steps. So the flashed weights were never the defect and swapping them fixes nothing — what the leak inflated was the *online* score, not the exported model. `export_causal_weights.py` → `causal_weights.json`.

Debounce: on the fused Gas Index it absorbed 12.4% of raw level transitions (1,569 → 1,374 over the full series). It is a flicker filter, not a false-alarm killer — claims that it removes "more than half" of false alarms are not supported by any measurement here.

Alarm fusion: the device emits `final_alarm_level = max(current, forecast)`. That `max()` changes the output on only **0.697%** of eval samples (1,190 of 170,817) and never lowers a level, so it buys precision-weighted nothing: against the actual level at *t*, level accuracy 99.55% → 98.95% and L2+ precision 0.982 → 0.959 for +0.11 pp of recall (F1 0.9820 → 0.9707); against the actual level at *t+18*, accuracy 94.43% → 94.23% and precision 0.769 → 0.755 for +0.55 pp of recall (F1 0.7687 → 0.7643). It stays in the firmware because over-alarming is the conservative choice for a gas detector, not because it measures better. `check_fused_alarm_path.py`.

Improvement percentages only mean something next to their cadence, their horizon, and a persistence baseline measured on the same variant. Replaying the reports' own pipeline (30 s resample, min-max to [0,1], median 6, baseline 180, EPS 0.01) at its t+6 horizon gives persistence 0.0099 vs the leaky loop 0.0096 = +2.5%, against their +2.21% — so Bảng 10 is the same loop with the same leak, and its AR(1) row (+2.54%) is a *causal* batch fit being compared against a leaky online one. Quote the triple, never the percentage alone.

Correction to an earlier revision of this file: the claim that "offline least squares reaches +7.06% at 30 s / t+6, so the reports' Bảng 10 understates the model" was measured **in-sample** — that fit was solved over the whole series and then scored on its own second half. It is void. Fitted and scored out-of-sample, least squares on the same 8 features does not beat persistence at any horizon, so Bảng 10 overstates the model rather than understating it, and "one online SGD pass underfits" was never the issue.

What does hold up is the current-state pipeline rather than the forecast: median filter → MA baseline → detrend → percentage change → z-score → Gas Index fusion → K-Means levels → debounce. Its levels reproduce from TD3 (centroids -3.625 / 0.114 / 5.247 / 34.254%, boundaries -1.8 / 2.7 / 19.8, silhouette 0.678), and its C++ port is exact (`verify_firmware_port.py`: max abs difference 0.000000 on `gas_index_pct`, 100% raw level agreement over all 341,670 rows).

**Quick Start**

    # 1. Dashboard (backend + frontend together)
    cd Dashboard
    npm install
    npm run dev          # Vite on :5173, API on :5000, /api proxied
    # Backend only: npm run server

    # 2. Point the backend at your Sheet
    #    Edit Dashboard/Backend/server.js -> DEFAULT_SHEET_URL (and seedGoogleSheets.js
    #    for the fallback). The Sheet must be shared "anyone with the link can view".
    #    Tabs are named "YYYY_MM" (2026_09, 2026_10, 2026_11) and the backend picks the
    #    newest by sorting tab names with localeCompare, so a "MM.YYYY" tab would sort
    #    *below* every "YYYY_MM" one and be ignored. Keep the YYYY_MM naming.

    # 3. ESP32 firmware
    Open Firmware_esp32/firmware/Full_version/Full_version.ino in Arduino IDE.
    Install libraries: WiFiManager, DHT sensor library. Board: ESP32 Dev Module.
    Paste your Apps Script Web App URL into cloud_core0.ino -> ggScript.
    Upload. On first boot the device hosts AP "ESP32_AirQuality" (password 12345678);
    join it and set your WiFi credentials, then it reboots onto that network.

If the IDE reports `fatal error: WiFiManager.h: No such file or directory` while the libraries are installed, the IDE and the CLI are using different sketchbooks. This happens when OneDrive "Known Folder Move" redirects *Documents*: the IDE creates an empty `OneDrive\Documents\Arduino` and installs nothing there, while the libraries live in `Documents\Arduino\libraries`. Check File > Preferences > Sketchbook location, or link the two with `New-Item -ItemType Junction -Path "$env:USERPROFILE\OneDrive\Documents\Arduino\libraries" -Target "$env:USERPROFILE\Documents\Arduino\libraries"`.

On first boot the firmware needs 360 samples (one hour at 10 s) to fill its baseline and z-score windows. Until then it reports the current level only and mirrors it as the forecast.

Verified build (arduino-cli 1.6.0, `esp32:esp32` core 3.3.11): **1,150,840 bytes = 87 % of program storage, 75,080 bytes = 22 % of dynamic memory, zero warnings from the three sketch files** under `--warnings all` (the only warnings in the build come from WiFiManager itself).

    winget install --id ArduinoSA.CLI          # adds C:\Program Files\Arduino CLI to PATH
    arduino-cli compile --fqbn esp32:esp32:esp32 --warnings all --export-binaries \
      Firmware_esp32/firmware/Full_version
    arduino-cli upload -p COM<x> --fqbn esp32:esp32:esp32 \
      Firmware_esp32/firmware/Full_version

The board id for "ESP32 Dev Module" is `esp32:esp32:esp32` in core 3.x — `esp32:esp32:esp32dev` was removed and now fails with "Invalid FQBN". The standalone CLI shares the IDE's data directory, so the `esp32` core and the sketchbook libraries are already there; it resolves the sketchbook as `Documents\Arduino`, so it also builds when the IDE (redirected to OneDrive) cannot find them.

**Flash log — 2026-12-17, the threshold + baseline-divisor + settle build above.** Flashed to COM10, all four segments `Hash of data verified`. `verify_firmware_port.py` over the full TD3 year: bounds gate `[-1.8, 1.5, 19.8]` OK, `gas_index_pct` max|diff| **0.000000**, raw level agreement **100 %**, and the resulting output share is **L2+ 11.15 %** — which is exactly the 161 min/day the bound sweep predicted, so the TD3 model transferred without drift. On the bench, the first 100 s after reset showed `Cur_%: 0.00` at the first samples (the count-based divisor, instead of the -3.6 % the fixed-360 divisor produced off a 0.2833 boot seed) and then the MQ burn-in ramp reached **+2.00 %** while `Cur_L` stayed **L1** — the settle clamp doing its job. Without `SETTLE_SAMPLES` that same transient produced a false **L2** on a clean room within 20 s, observed on the previous flash 13:03:18-13:03:38.

That bench observation is why `SETTLE_SAMPLES` exists. For the first minutes the baseline window holds only a handful of samples, so a post-power-on MQ drift is indistinguishable from a real leak; the clamp caps the *raw* level at L1 for 60 samples (10 min) — capped before `applyDebounce`, so the state machine never enters L2 and cannot snap to it the moment the clamp lifts.

Evidence that the clamp hides a transient rather than creating the quiet: an 11-minute capture (66 samples, 13:20:43-13:31:35) spanning the moment the clamp lifted at ~13:27 shows **zero** L2/L3 — 59 samples at L1, 7 at L0 — with `Cur_%` between **-3.06 and +0.83 %** and sitting at -0.2 to -0.5 % across the lift itself, i.e. the burn-in had decayed on its own and the operating point is at zero rather than the -3.6 % the old fixed divisor produced. The overnight quiet-hours check (predicted ~161 min/day at L2+ once the room sees real activity) is still outstanding.

**Hardware Setup**

MQ-2, MQ-3 and MQ-4 share a 12-bit ADC read on GPIO33/34/35 and DHT11 sits on GPIO5. The MQ sensors need a preheat period; `MLTrain_Notebook/Notebook/docs/Find R0/timR0.ino` is the sketch used to measure clean-air R0. Wiring and block diagrams are in `Firmware_esp32/hardware/`.

**Known Issues**

- **The MOLR forecast has no measured skill, and every improvement ever published for it is lookahead.** The training loop updates the weights at step *i* with a target that needs `y(i+H)`, so the learner has seen H-1 of its own H future steps before being scored. Made causal, it is ~7% *worse* than persistence at t+5 / t+18 / t+24. This invalidates the notebook's +11.95%, the retrain's +10.59%, and — via the same loop — Bảng 10's +2.21% in `docs/`. Note that re-fitting with the update delayed by H is **not** a fix: it returns identical constants (Σ|w| 0.4497, bias +0.033451, `export_causal_weights.py`), because both loops apply the same update sequence and differ only over the last H steps — the leak inflated the *online* score, not the exported model. The real options are to let the device learn online **causally** (measured −7.3%, i.e. worse than doing nothing, and it adds a weight-drift path with no telemetry), or to drop the forecast claim and ship the current-level classifier, which is the part that works. Until then `pred_alarm_level` should be read as "the current level, delayed".
- **TD3 is 39.5 days of recording spread across a year, not a year of data.** 341,670 rows at 10 s is 11.77% of the 336-day span, in 14 blocks: the 9th-10th of every month Jan→Dec (~2 days each), plus Aug 29-31, Sep 9, and **Sep 13-30 = 149,086 rows = 43.6% of the file**. September alone is 46%, so the K-Means centroids and the MOLR weights are effectively September's. 4,914 samples (1.44%) sit where a rolling window crosses a month-long seam, which no code masks.
- **L3 is 484 samples = 1.34 h, in 18 runs.** The upper K-Means boundary (19.8%) rests on that. No claim about detecting or forecasting the critical level is supported by this dataset.
- **No failure telemetry in the logged data, and no hold-out set.** Column C `Sensor Reading Status` is `Success` for all 341,677 rows, and the firmware keeps the previous temperature/humidity when the DHT read returns NaN and uploads anyway — so a sensor hang is indistinguishable from a stable room (humidity holds one identical value for 3,641 samples = 10.1 h). The firmware now counts consecutive DHT failures in `dht_fail_streak`, warns on Serial, and Core 0 flags the upload — but the Sheet schema is unchanged, so **the recorded row still looks normal**; closing that needs a new column in the Apps Script web app. TD1 sits at a different installation (MQ4 median 97 → 1531 / 1635), so it cannot validate TD3's thresholds.
- **MQ channels have far less than 12 bits of usable resolution.** Over 341,670 samples MQ2 takes 373 distinct values, MQ3 436, MQ4 105; the fused Gas Index spans only 0.0475-0.1342, i.e. 8.7% of full scale, so dividing by 4095 discards roughly 4 bits. This is also why the reports' min-max pipeline and the committed `/4095` pipeline produce RMSE figures an order of magnitude apart.
- `MLTrain_Notebook/Notebook/ML/ReviewData.ipynb` has never run: zero outputs, `execution_count: null`, and it uses `df_raw` on two live lines while `df_raw` is only assigned inside a commented-out block, so it raises `NameError`. No data-review result exists anywhere in the repository.
- The dashboard thresholds are now read from `GAS_LEVEL_BOUNDS_PCT` in `Dashboard/src/services/analyticsService.js` instead of the old hard-coded 33.1 / 176.9 lines, and the "MOLR t+6" heading in `SafetyAlert.jsx` says t+18. That file is a **third copy** of the constants — nothing asserts it matches `retrain_report.json`, and `Dashboard/node_modules` does not exist on this machine, so no dashboard build has ever verified the change.
- **The device forgets a leak that plateaus.** Because the baseline is a trailing mean, a concentration that rises and then *stays* high decays back toward L1 as the window fills: measured on TD3 with a synthetic +8 % step held permanently, the signal is at L2+ only **11 %** of the 30-180 min window. A rolling-minimum baseline and peak-hold were both measured at a matched alarm budget and only reached 21 % and 11 % respectively, so this is not fixable by re-tuning the statistic — it needs memory longer than 60 min, or accepting far more alarms.
- `WARMUP_SAMPLES` is still 360, but it no longer gates the alarm: `final_state_now` is computed before the gate, so the device reports a level from the first sample. The gate only holds back `pred_alarm_level`, and it must stay at 360 while `calculateZscore` divides by a fixed 360 over zero-seeded history — lowering it alone would publish forecasts built on inflated z-scores.
- `WiFiClientSecure.setInsecure()` skips TLS certificate validation for the Google upload.
- Secrets are committed: Apps Script URL, the legacy ThingSpeak API key, and WiFi credentials.
- `Dashboard/database/database.sqlite` (~11 MB) is tracked in git.
- `/api/predict` (backend) and `fetchForecasts()` (frontend) are unreachable dead code; the real forecast is computed on the ESP32.
- MQ channels are raw ADC counts, not ppm, so absolute levels are only comparable within one sensor installation.
- The reports under `docs/` are built on a **different experiment**, not a wrong one: a 30 s resample of the same station, online min-max scaling to [0,1], median window 6, baseline window 180, EPS 0.01 and a **t+6** horizon — and, as it turns out, on the **longest contiguous block only** (2024-09-13 → 09-30, 43.6% of TD3). `corelation matrix.png` reads r(MQ2,MQ3) 0.376 / r(MQ2,MQ4) 0.373 / r(MQ3,MQ4) 0.769, which reproduces as that block at 30 s median-filtered (measured **0.367 / 0.382 / 0.784**); the whole file gives 0.240 / 0.369 / 0.535 and the January block 0.853 / 0.804 / 0.950, so nothing else in TD3 matches. Its results table (Bảng 10, shipped as an image in `MLTrain_Notebook/Notebook/docs/Diagram/MOLR predict 02.png`) reads persistence 7.0360 / AR(1) 6.8575 (+2.54%) / MOLR 6.8808 (+2.21%), and that scale is now reproducible: replaying the September block at 30 s with the report's own §2.2.1 pipeline on the pct-change signal gives persistence **7.4856** / AR(1) **7.3386 (+1.96%)** / leaky MOLR **7.0566 (+5.73%)** — all three within ~6% of the published figures (`replay_report_september.py`). The same replay with the update made causal gives **9.0944, i.e. −21.5%**, so in the reports' own configuration too the honest model is much worse than copying the current reading. The script that produced Bảng 10 was never committed, and its MOLR row is inflated by the lookahead above while its AR(1) row is a causal batch fit.

**Authors**

Luong Ngoc Thien — Project Leader
https://github.com/Thienluong9999
System Design | Embedded Development | Machine Learning | AI-Assisted Development

    System Design: Designed the overall system architecture and defined system components.
    Embedded Firmware: Developed ESP32 firmware for sensor data acquisition and hardware communication.
    Data Analysis: Processed, preprocessed, and analyzed collected sensor data.
    Machine Learning: Developed, trained, and evaluated machine learning models.
    AI-Assisted Development: Leveraged AI tools for code generation, debugging, code optimization, and development workflow acceleration.

Tran Bao Van — Dashboard Developer
https://github.com/KelismaV
Dashboard Development | AI-Assisted Development

    Dashboard Development: Designed and developed the project dashboard, including UI design, data visualization, and system monitoring.
    AI Assistant Integration: Integrated AI assistant capabilities into the system.

Nguyen Viet Hieu — Dashboard Developer
https://github.com/NOOB2K6
    Dashboard Development and AI Assistant Integration, as above.

Vu Thuy Linh — Dashboard Developer
https://github.com/NOOB2K6
    Dashboard Development and AI Assistant Integration, as above.

**Acknowledgements**

Doan Thi Thu Ha — Project Communications | Competition Outreach
    Managed project communications and promotional activities, and represented the project in competitions.

Project Support

We acknowledge the following individuals for their participation and support during the project: Nguyen Van Danh, Kieu Hong Dinh, Phan Van Hai, Nguyen Thanh Cong — their internship provided additional support during development.

**License**

This project is licensed under the MIT License — see the LICENSE file for details.
