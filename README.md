# IoT Vet Air Quality System

Real-time air quality monitoring and 3-minute forecasting system for veterinary clinics and livestock housing. Uses ESP32 dual-core firmware (on-device ML), Google Sheets as the ingest layer, and a React + Node.js (SQLite) dashboard.

---

## Overview

In veterinary clinics, staff adapt to persistent odors over time, so manual checks or fixed ventilation schedules often miss gas buildups from waste and disinfectants. This station samples MQ-2, MQ-3, MQ-4, and DHT11 sensors continuously, classifies air quality into four relative levels (L0 to L3), and forecasts gas change 3 minutes ahead directly on the ESP32. No external inference server is required.

---

## System Architecture

![System Structure](Firmware_esp32/hardware/systemStructure.png)

HTML architecture diagram (download and open locally to view): [docs/Project_structure.html](docs/Project_structure.html)

```text
ESP32 (Dual-Core FreeRTOS)
├── Core 1 (Sampling & Edge AI)
│   ├── Reads DHT11 (GPIO5) + MQ2/3/4 (GPIO33/34/35) every 10 s
│   ├── Averages 3 samples → 1 pipeline step every 30 s
│   ├── Hampel filter (win=6) → expanding min-max → Gas Index → 90-min baseline → pct change
│   ├── K-Means (k=4) thresholds → current level (L0–L3)
│   ├── MOLR (Cauchy-SGD online, 8 features) → 3-min forecast (t+6) → predicted level
│   └── Debounce filter (N=2 on ESP32, N=3 in notebook)
└── Core 0 (Cloud Upload)
    └── Sends HTTPS GET to Google Apps Script → appends a row to Google Sheets

Google Sheets (monthly tabs: YYYY_MM)
└── Node.js Express Backend (polls every 4 s)
    └── SQLite (WAL) → REST API + SSE → React Dashboard (http://localhost:5173)
```

Note: The ESP32 writes only to Google Sheets; the Node.js backend reads from Google Sheets. There is no direct ESP32-to-backend route.

---

## Project Structure

```text
IoT_Vet_Air_Quality_System/
├── Dashboard/                     # Web dashboard (React + Vite + Tailwind + Express + SQLite)
│   ├── Backend/                   # server.js (REST + SSE), db.js, seedGoogleSheets.js
│   ├── database/                  # SQLite database (database.sqlite)
│   └── src/                       # React UI (Overview, Prediction, Alerts, Table, Settings)
├── Firmware_esp32/
│   ├── firmware/Full_version/     # Active ESP32 code (Full_version.ino, ML_core1.ino, cloud_core0.ino)
│   └── hardware/                  # Wiring and system structure diagrams
├── MLTrain_Notebook/
│   ├── datasets/                  # train/TD3, validation/TD1_Part1, test/TD1_Part2 (.xlsx)
│   └── Notebook/ML/               # MLEsp32.ipynb (training & evaluation), ReviewData.ipynb
└── docs/                          # Research reports (.docx), summary slides (.pptx), architecture HTML
```

---

## Tech Stack

- Hardware / Firmware: ESP32, DHT11, MQ-2 / MQ-3 / MQ-4 (12-bit raw ADC), Arduino C++, FreeRTOS, WiFiManager, NTP
- Machine Learning: Python (NumPy, pandas, scikit-learn), K-Means (k=4), online MOLR with Cauchy-SGD
- Backend & Database: Node.js, Express, SQLite (better-sqlite3, WAL mode), PapaParse, Server-Sent Events (SSE)
- Frontend: React 18, Vite, Tailwind CSS, Recharts, Lucide Icons

---

## How the Model Works (Simple Summary)

1. **Clean & fuse gas signals:** Each MQ channel passes a Hampel filter (`window=6`, `k=3`) to remove spikes, scales with expanding min-max (`[0, 1]`), and averages into a single `Gas Index`.
2. **Measure change vs. rolling baseline:** Instead of fixed ppm limits, the firmware computes `% change` from a 90-minute rolling median (`180 × 30 s`).
3. **Classify risk level (K-Means, `k=4` trained on TD3 Sep 2024):**
   - **L0 (Safe):** `≤ -9.04%`
   - **L1 (Moderate):** `-9.04%` → `15.19%`
   - **L2 (Warning):** `15.19%` → `88.62%`
   - **L3 (Critical):** `> 88.62%`
4. **Forecast 3 minutes ahead (MOLR + Cauchy-SGD online):**
   - Uses **8 fixed-scale inputs** (no rolling z-score, so real amplitude is preserved): 4 clipped lags (`lag 0, 1, 6, 18` divided by `100`, clipped to `[-1, 2]`), `(Temp − 30) / 10`, `(Humid − 60) / 30`, `Hour_sin`, and `Hour_cos`.
   - Predicts the 3-minute delta (`y(t+6) − y(t)`) and adds it to the current `% change`.
   - Learns **strictly causally** on-device: predicts first, then updates weights using the sample from **6 steps ago (3 min)** once its actual outcome is known (with a gap guard so stalled periods are skipped).
   - Uses **Cauchy weighting** (`δ = 20.0`) to ignore sudden spikes and **separate L2 penalties** (`l2_lag = 0.005`, `l2_env = 0.5`) to prevent environmental drift (`lr = 0.02`).

---

## Measured Results (TD3, Causal Evaluation)

Scored on the second half of `TD3_ESP32_SMELL.xlsx` (`n = 49,127` 30-second steps, `t+6 = 3 min` horizon, zero future leakage):

| Model | RMSE (% pts) | MAE (% pts) | vs. Persistence |
|---|---:|---:|---:|
| Persistence (`y(t)` copied to `t+6`) | 5.7789 | 1.8784 | 0.00% |
| AR(1) (batch) | 5.6180 | 1.8800 | +2.78% |
| **MOLR (Cauchy-SGD online)** | **5.6144** | **1.8139** | **+2.85%** |

- **Peak zone (`≥ L2`, `> 15.19%`):** RMSE `21.9927 → 21.3613` (`+2.87%`), MedAPE `14.50% → 13.41%`.
- **Statistical check:** 95% block-bootstrap CI for `ΔRMSE (MOLR − Persistence)` is **`[-0.3256, -0.0526]`** (statistically significant improvement).
- **Debounce (`N = 3` in notebook):** cuts raw level flips from `1,820` to `766`.
- **Cross-dataset warm start (from TD3 weights):** improves RMSE on `TD1_Part1` (`+1.98%`), `TD1_Part2` (`+1.80%`), and `LIVE_2026` (`+2.30%`).
- **Firmware verification:** C++ vs. Python parity test over `20,000` TD3 steps passed (`max |pred_pct diff| = 4.87e-4`). ESP32 build uses `1,149,948 B` Flash (`87%`) and `51,008 B` global RAM (`15%`).

---

## Quick Start

### 1. Run the Dashboard
```bash
cd Dashboard
npm install
npm run dev
```
- Frontend: `http://localhost:5173`
- Backend API: `http://localhost:5000`

*(To connect your own Google Sheet, update `DEFAULT_SHEET_URL` in `Dashboard/Backend/server.js` and `seedGoogleSheets.js`. Use `YYYY_MM` tab names such as `2026_09`, `2026_10`, `2026_11`.)*

### 2. Run the Training Notebook
Open `MLTrain_Notebook/Notebook/ML/MLEsp32.ipynb` locally or in Google Colab. It automatically loads `MLTrain_Notebook/datasets/train/TD3_ESP32_SMELL.xlsx` (or prompts upload on Colab).

### 3. Build & Flash ESP32 Firmware
```bash
arduino-cli compile --fqbn esp32:esp32:esp32 Firmware_esp32/firmware/Full_version
arduino-cli upload -p COM<x> --fqbn esp32:esp32:esp32 Firmware_esp32/firmware/Full_version
```
On first boot, connect to Wi-Fi AP **`ESP32_AirQuality`** (password: **`12345678`**) to enter your Wi-Fi credentials. Required Arduino libraries: `WiFiManager`, `DHT sensor library`.

---

## Hardware Setup

![Hardware Setup](Firmware_esp32/hardware/hardware.png)

## Notes & Known Limitations

- MQ readings are **raw ADC values**, not calibrated ppm; thresholds are relative to the sensor's own baseline.
- Live 2026 logs use a wider seed range (`MQ_MIN_SEED` / `MQ_MAX_SEED`) than `TD3`, so `gas_index_pct` is quieter; recalibrate bounds if you deploy on a new sensor unit.
- `WiFiClientSecure.setInsecure()` is used for HTTPS uploads to Google Apps Script.
- `Dashboard/Backend/db.js` caches prepared statements so `better-sqlite3` runs stably on Node.js v24+.

---

## Authors

**Luong Ngoc Thien** — Project Leader ([GitHub](https://github.com/Thienluong9999))
- System Design, Embedded Firmware, Data Analysis, Machine Learning, AI-Assisted Development

**Tran Bao Van** — Dashboard Developer ([GitHub](https://github.com/KelismaV))
- Dashboard Development & AI Assistant Integration

**Nguyen Viet Hieu** — Dashboard Developer ([GitHub](https://github.com/NOOB2K6))
- Dashboard Development & AI Assistant Integration

**Vu Thuy Linh** — Dashboard Developer ([GitHub](https://github.com/NOOB2K6))
- Dashboard Development & AI Assistant Integration

---

## Acknowledgements

- **Doan Thi Thu Ha** — Project Communications & Competition Outreach
- **Project Support:** Nguyen Van Danh, Kieu Hong Dinh, Phan Van Hai, Nguyen Thanh Cong

---

## License

This project is licensed under the MIT License — see the [LICENSE](LICENSE) file for details.
