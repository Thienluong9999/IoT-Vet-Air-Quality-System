//====TAB3: Tien xu ly 30s + MOLR (SGD online) - port tu MLEsp32.ipynb
#include<Arduino.h>
#include<math.h>

//======= Hang so pipeline (khop CONFIG cua notebook) =======
// Khong tang len 0.01: baseline ~0.22, 0.01 chiem ~4.5% mau so, pct bi nen.
#define ESP_VAL 1e-8f

// Nguong K-Means k=4 tren pct thang 9/2024: centroid [-18.64, 0.57, 29.80, 147.43] -> midpoint.
#define ALARM_BOUND_L0_L1  (-9.04f)
#define ALARM_BOUND_L1_L2  (15.19f)
#define ALARM_BOUND_L2_L3  (88.62f)

#define PIPE_ACCUM   3                  // gop 3 mau 10s = 1 buoc 30s (resample("30s").mean())
#define HAMPEL_WIN   6
#define HAMPEL_K     3.0f
#define HAMPEL_SIGMA 1.4826f
#define MA_WINDOW    180
#define PCT_WINDOW   (MA_WINDOW + 18)   // du cho z-score cua lag 18
#define Z_STD_FLOOR  0.01f
#define WARMUP_STEPS 19                 // du >=2 mau cho z lag18 (row 19 cua df_molr)
#define DEBOUNCE_CONFIRM 2              // 2 buoc = 60s; lech notebook (3) co chu dich de bat puff ngan

// Seed = min/max raw MQ da Hampel tren toan bo log live 2026_09..12 (Sheet cac tab).
// San lay theo thang nong nhat (09/2026): raw mua lanh thap hon ~2-3 lan, seed sat mua
// lam norm sap ve 0 -> pct no +-100%, bao gia. San rong thi yen, puff ga (MQ2 +200) van ra L2.
const float MQ_MIN_SEED[3] = {415.0f, 415.0f, 221.0f};
const float MQ_MAX_SEED[3] = {1453.0f, 1228.0f, 1017.0f};

// Trong so boot tu notebook (online causal, t+6 buoc = 3 phut, lr=1e-4, L2=3.0).
// [0..3] pct z lag 0/1/6/18, [4] temp z, [5] humid z, [6..7] hour sin/cos.
// RMSE 5.7872 vs persistence 5.7790 (-0.14%).
float w[8] = {
     -0.043787f, -0.045171f, -0.078053f, -0.074955f,
      0.030293f, -0.042152f,  0.003257f, -0.013238f
};
float bias = -0.040987f;

// lr/l2 chon tren nua dau TD3, khong chan |e| (giong notebook).
#define MOLR_H    6
#define MOLR_LR   0.0001f
#define MOLR_L2   3.0f

// Vong H cap (feature, y) gan nhat: doc cap cu -> cap nhat -> ghi de cap moi.
float ml_x[MOLR_H][8];
float ml_y[MOLR_H];
int ml_slot = 0;
bool ml_ready = false;
unsigned long ml_updates = 0;

//======= Buffer trang thai (chi Core 1 ghi) =======
struct MqChannel {
  float raw[HAMPEL_WIN];
  float dev[HAMPEL_WIN];   // |x - rolling median| tai tung mau, tinh rolling MAD
  int n_raw;
  int n_dev;
  float vmin, vmax;        // expanding min/max cua mau da Hampel
};
MqChannel mq_ch[3];

float gi_hist[MA_WINDOW];    int gi_n = 0;
float pct_hist[PCT_WINDOW];  int pct_n = 0;
float temp_hist[MA_WINDOW];  int temp_n = 0;
float humid_hist[MA_WINDOW]; int humid_n = 0;
float median_tmp[MA_WINDOW];

int step_t = 0;
float acc_mq2 = 0, acc_mq3 = 0, acc_mq4 = 0, acc_temp = 0, acc_humid = 0;
int acc_count = 0;

int cur_state_now = 0, pend_state_now = 0, count_now = 0;
int cur_state_future = 0, pend_state_future = 0, count_future = 0;

volatile int cur_alarm_level = 0;
volatile int pred_alarm_level = 0;
volatile int final_alarm_level = 0;

// Da chot cua buoc 30s gan nhat, chia se cho Core 0
volatile float clean_temp = 0.0;
volatile float clean_humid = 0.0;
volatile float clean_mq2 = 0.0;
volatile float clean_mq3 = 0.0;
volatile float clean_mq4 = 0.0;
volatile float clean_gas_index = 0.0;
volatile float clean_gas_index_pct = 0.0;
volatile float clean_pred_gas_index = 0.0;
volatile unsigned long clean_seq = 0;   // tang 1 moi buoc 30s, Core 0 chi upload khi doi
portMUX_TYPE clean_mux = portMUX_INITIALIZER_UNLOCKED;


//========== HELPER FUNCTIONS ==========

void portInit() {
  for (int k = 0; k < 3; k++) {
    mq_ch[k].n_raw = 0;
    mq_ch[k].n_dev = 0;
    mq_ch[k].vmin = MQ_MIN_SEED[k];
    mq_ch[k].vmax = MQ_MAX_SEED[k];
  }
  gi_n = pct_n = temp_n = humid_n = 0;
}

float median_copy(const float *src, int n) {
  for (int i = 0; i < n; i++) median_tmp[i] = src[i];
  for (int i = 1; i < n; i++) {
    float key = median_tmp[i];
    int j = i - 1;
    while (j >= 0 && median_tmp[j] > key) {
      median_tmp[j + 1] = median_tmp[j];
      j--;
    }
    median_tmp[j + 1] = key;
  }
  if (n & 1) return median_tmp[n >> 1];
  return 0.5f * (median_tmp[(n >> 1) - 1] + median_tmp[n >> 1]);
}

void pushHist(float *buf, int &n, int cap, float v) {
  if (n < cap) {
    buf[n++] = v;
  } else {
    for (int i = 0; i < cap - 1; i++) buf[i] = buf[i + 1];
    buf[cap - 1] = v;
  }
}

void stepMq(int k, float x, float &cleaned, float &norm) {
  MqChannel &c = mq_ch[k];

  if (c.n_raw < HAMPEL_WIN) {
    c.raw[c.n_raw++] = x;
  } else {
    for (int i = 0; i < HAMPEL_WIN - 1; i++) c.raw[i] = c.raw[i + 1];
    c.raw[HAMPEL_WIN - 1] = x;
  }
  float med = median_copy(c.raw, c.n_raw);
  float d = fabsf(x - med);

  if (c.n_dev < HAMPEL_WIN) {
    c.dev[c.n_dev++] = d;
  } else {
    for (int i = 0; i < HAMPEL_WIN - 1; i++) c.dev[i] = c.dev[i + 1];
    c.dev[HAMPEL_WIN - 1] = d;
  }
  float rmad = median_copy(c.dev, c.n_dev);

  cleaned = (d > HAMPEL_K * HAMPEL_SIGMA * rmad) ? med : x;
  if (cleaned < c.vmin) c.vmin = cleaned;
  if (cleaned > c.vmax) c.vmax = cleaned;
  norm = (cleaned - c.vmin) / (c.vmax - c.vmin + ESP_VAL);
}

// z-score cua buf[j] tren window <=MA_WINDOW; j < 1 -> false.
bool zwindow(const float *buf, int j, float &z) {
  if (j < 1) return false;
  int start = j - MA_WINDOW + 1;
  if (start < 0) start = 0;
  int cnt = j - start + 1;
  float sum = 0.0f;
  for (int i = start; i <= j; i++) sum += buf[i];
  float mean = sum / (float)cnt;
  float ss = 0.0f;
  for (int i = start; i <= j; i++) {
    float d = buf[i] - mean;
    ss += d * d;
  }
  float sd = sqrtf(ss / (float)(cnt - 1));
  if (sd < Z_STD_FLOOR) sd = Z_STD_FLOOR;
  z = (buf[j] - mean) / sd;
  return true;
}

void extractFeature(float *X, float hour_sin, float hour_cos, float temp_z, float humid_z) {
  const int lags[4] = {0, 1, 6, 18};
  for (int i = 0; i < 4; i++) {
    float z = 0.0f;
    zwindow(pct_hist, pct_n - 1 - lags[i], z);
    X[i] = z;
  }
  X[4] = temp_z;
  X[5] = humid_z;
  X[6] = hour_sin;
  X[7] = hour_cos;
}

float predictML(const float *X) {
  float prediction = bias;
  for (int i = 0; i < 8; i++) {
    prediction += X[i] * w[i];
  }
  return prediction;
}

// 1 buoc SGD tre H buoc: xo = X(t-H), y = pct(t).
void molrLearn(const float *X, float y_now) {
  if (ml_ready) {
    float *xo = ml_x[ml_slot];
    float e = bias;
    for (int i = 0; i < 8; i++) e += xo[i] * w[i];
    e -= (y_now - ml_y[ml_slot]);
    for (int i = 0; i < 8; i++) w[i] -= MOLR_LR * (e * xo[i] + MOLR_L2 * w[i]);
    bias -= MOLR_LR * e;
    ml_updates++;
  }
  for (int i = 0; i < 8; i++) ml_x[ml_slot][i] = X[i];
  ml_y[ml_slot] = y_now;
  ml_slot++;
  if (ml_slot >= MOLR_H) {
    ml_slot = 0;
    ml_ready = true;
  }
}

int getKMeansLable(const float &pct) {
  if (pct <= ALARM_BOUND_L0_L1) return 0;
  if (pct <= ALARM_BOUND_L1_L2) return 1;
  if (pct <= ALARM_BOUND_L2_L3) return 2;
  return 3;
}

int applyDebounce(int raw_state, int &current_state, int &pending_state, int &confirm_count, int n_confirm) {
  if (raw_state == current_state) {
    confirm_count = 0;
    pending_state = raw_state;
  } else {
    if (raw_state == pending_state) {
      confirm_count++;
      if (confirm_count >= n_confirm) {
        current_state = raw_state;
        confirm_count = 0;
      }
    } else {
      pending_state = raw_state;
      confirm_count = 1;
    }
  }
  return current_state;
}


//======== CORE ML PROCESS ==========

void pipelineStep(float mq2, float mq3, float mq4, float temp, float humid) {
  float c2, c3, c4, n2, n3, n4;
  stepMq(0, mq2, c2, n2);
  stepMq(1, mq3, c3, n3);
  stepMq(2, mq4, c4, n4);
  float gas_index = (n2 + n3 + n4) / 3.0f;

  pushHist(gi_hist, gi_n, MA_WINDOW, gas_index);
  float base = median_copy(gi_hist, gi_n);
  float pct = ((gas_index - base) / (base + ESP_VAL)) * 100.0f;
  if (pct < -100.0f) pct = -100.0f;
  else if (pct > 400.0f) pct = 400.0f;

  pushHist(pct_hist, pct_n, PCT_WINDOW, pct);
  pushHist(temp_hist, temp_n, MA_WINDOW, temp);
  pushHist(humid_hist, humid_n, MA_WINDOW, humid);

  int raw_now = getKMeansLable(pct);
  if (step_t == 0) {
    cur_state_now = raw_now;
    pend_state_now = raw_now;
    count_now = 0;
  }
  int lvl_now = applyDebounce(raw_now, cur_state_now, pend_state_now, count_now, DEBOUNCE_CONFIRM);

  bool valid = (step_t >= WARMUP_STEPS);
  float pred_pct;
  if (valid) {
    float temp_z = 0.0f, humid_z = 0.0f;
    zwindow(temp_hist, temp_n - 1, temp_z);
    zwindow(humid_hist, humid_n - 1, humid_z);

    struct tm timeinfo;
    int hour = 12;
    if (getLocalTime(&timeinfo)) hour = timeinfo.tm_hour;
    float hour_sin = sinf(2.0f * PI * hour / 24.0f);
    float hour_cos = cosf(2.0f * PI * hour / 24.0f);

    float X[8];
    extractFeature(X, hour_sin, hour_cos, temp_z, humid_z);
    pred_pct = pct + predictML(X);
    molrLearn(X, pct);   // hoc SAU du bao, khong nhin thay t+1
  } else {
    pred_pct = pct;
  }

  int raw_pred = getKMeansLable(pred_pct);
  if (step_t == 0) {
    cur_state_future = raw_pred;
    pend_state_future = raw_pred;
    count_future = 0;
  }
  int lvl_pred = applyDebounce(raw_pred, cur_state_future, pend_state_future, count_future, DEBOUNCE_CONFIRM);
  int lvl_final = max(lvl_now, lvl_pred);

  // Ghi ca cum trong 1 critical section de Core 0 khong doc tron 2 chu ky.
  taskENTER_CRITICAL(&clean_mux);
  clean_temp = temp;
  clean_humid = humid;
  clean_mq2 = c2;
  clean_mq3 = c3;
  clean_mq4 = c4;
  clean_gas_index = gas_index;
  clean_gas_index_pct = pct;
  clean_pred_gas_index = pred_pct;
  cur_alarm_level = lvl_now;
  pred_alarm_level = lvl_pred;
  final_alarm_level = lvl_final;
  clean_seq = clean_seq + 1;
  taskEXIT_CRITICAL(&clean_mux);

  Serial.print("Gas_Index: "); Serial.print(gas_index, 4);
  Serial.print(" | Cur_%: "); Serial.print(pct, 2);
  Serial.print(" | Pred_%: "); Serial.print(pred_pct, 2);
  Serial.print(" | Cur_L: L"); Serial.print(lvl_now);
  Serial.print(" | Pred_L: L"); Serial.println(lvl_pred);

  if (step_t == 0) {
    float sw = 0.0f;
    for (int i = 0; i < 8; i++) sw += fabsf(w[i]);
    Serial.printf("[ML] port30: bounds %.2f/%.2f/%.2f | boot sum|w|=%.4f bias=%+.6f | MOLR tu buoc %d\n",
                  ALARM_BOUND_L0_L1, ALARM_BOUND_L1_L2, ALARM_BOUND_L2_L3, sw, bias, WARMUP_STEPS);
  }
  // Moi 120 buoc (1 gio) + lan update SGD dau tien
  if (valid && (ml_updates == 1 || (step_t - WARMUP_STEPS) % 120 == 0)) {
    float sum_abs_w = 0.0f;
    for (int i = 0; i < 8; i++) sum_abs_w += fabsf(w[i]);
    Serial.printf("[ML] online: sum|w|=%.4f bias=%+.6f updates=%lu\n",
                  sum_abs_w, bias, ml_updates);
  }

  step_t++;
}

// Goi moi 10s tu loop(): gop 3 mau thanh 1 buoc 30s roi chay pipelineStep().
void runMachineLearning() {
  if (step_t == 0 && acc_count == 0) {
    Serial.println("[AI] initialing... Please waiting!");
    portInit();
  }
  acc_mq2 += mSensor[0].analogVal;
  acc_mq3 += mSensor[1].analogVal;
  acc_mq4 += mSensor[2].analogVal;
  acc_temp += dSensor.temper;
  acc_humid += dSensor.humid;
  acc_count++;
  if (acc_count < PIPE_ACCUM) return;

  float mq2 = acc_mq2 / PIPE_ACCUM;
  float mq3 = acc_mq3 / PIPE_ACCUM;
  float mq4 = acc_mq4 / PIPE_ACCUM;
  float temp = acc_temp / PIPE_ACCUM;
  float humid = acc_humid / PIPE_ACCUM;
  acc_mq2 = acc_mq3 = acc_mq4 = acc_temp = acc_humid = 0.0f;
  acc_count = 0;

  pipelineStep(mq2, mq3, mq4, temp, humid);
}
