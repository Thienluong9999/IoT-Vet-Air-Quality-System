//====TAB3: Data preprocessing & Multivariate Linear Regression(MOLR) to predict
#include<Arduino.h>
#include<math.h>

//=======Local variable=======

// EPS khớp với EPS = 1e-8 trong pipeline train. KHONG duoc dat 0.01:
// baseline gas_index chi ~0.0646 nen 0.01 = 15% mau so, gas_index_pct bi
// nen 13.4% va toan bo weights/nguong mat hieu luc.
#define ESP_VAL 1e-8f

//weight and b for MOLR (8 đặc trưng: 4 lag Gas_Index + Temp + Humid + 2 chu kỳ giờ)
// Retrain TD3 (341,670 mau @10s), horizon t+18 = 3.0 phut, SGD online lr=0.001, ridge 0.01
// Nguon: MLTrain_Notebook/Notebook/ML/retrain_gas_index.py -> retrain_report.json["weights"]["readme_3min"]
//
// pred_alarm_level KHONG phai la canh bao som 3 phut. Vong train goc cap nhat w o
// buoc i bang target y(i+H)-y(i), tuc la da nhin thay H-1 mau tuong lai, nen con so
// "+10.59% tot hon persistence" la lookahead. Hoan moi update tre H mau (causal) thi
// mo hinh kem persistence 7.3% o t+18. Ban than bo trong so frozen duoi day cham
// -0.12% (level acc 94.51% vs 94.63% cua persistence), va fit leaky hay fit causal
// deu ra dung mot bo (sum|w| = 0.4497, bias = +0.033451) vi ca hai ap dung cung mot
// chuoi update, chi lech nhau H buoc cuoi. Doc pred_alarm_level la "muc hien tai, co tre".
// Kiem chung: MLTrain_Notebook/Notebook/ML/check_causal_metrics.py, export_causal_weights.py
float w[8] = {
     -0.183024f, // w[ 0]: Gas_Index_pct_change_lag0_zscore
      0.090484f, // w[ 1]: Gas_Index_pct_change_lag1_zscore
      0.048896f, // w[ 2]: Gas_Index_pct_change_lag6_zscore
     -0.009283f, // w[ 3]: Gas_Index_pct_change_lag18_zscore
      0.030031f, // w[ 4]: Temperature_zscore
      0.005378f, // w[ 5]: Humidity_zscore
      0.067828f, // w[ 6]: Hour_sin
      0.014810f  // w[ 7]: Hour_cos
};
float bias = 0.033451f; // Hệ số lệch b từ mô hình Python

// Horizon cua MOLR la t+18 mau. SAMPLE_PERIOD_MS = 10000 (Full_version.ino)
// nen 18 mau = 3.0 phut. Doi cadence thi phai doi luon weight va WARMUP_SAMPLES.
#define WARMUP_SAMPLES  360   // 360 lan ghi dau tien moi lap day ca 360 slot

//data structure for sensor
struct SensorBuffer{
  float raw_history[5];         //then calculate median
  float median_history[360];    //then calculate Baseline(360)
  float pct_change_history[360];//calculate Z-SCORE
  float zScore_history[360];    //then calculate lag(0,1,6,18);
  float last_pct_change;
};

// Buffer cho từng cảm biến (giữ nguyên 100% tiền xử lý riêng lẻ từng con)
SensorBuffer mq2_buf, mq3_buf, mq4_buf, temp_buf, humid_buf;

// Buffer cho chuỗi đơn biến Gas Index (cho mô hình 6 đặc trưng)
SensorBuffer gas_index_buf;

// Khai báo prototype để sửa lỗi Arduino IDE tự động đưa hàm lên đầu file (bị lỗi chưa thấy struct)
void initSensorBuffer(SensorBuffer &buf, float initial_val);
float processSensor(float new_val, SensorBuffer &buf);

//realtime index
int idx_5 =0;
int idx_360 =0;

//Debounce state variable
//1.current(K-means):
int cur_state_now = 0;    // Mặc định lúc vừa bật máy là mức bình thường (L1)
int pend_state_now = 0;
int count_now = 0;
// 2.future (MOLR forecast)
int cur_state_future = 0;
int pend_state_future = 0;
int count_future = 0;

bool is_warmed_up=false;
int warmup_counter = 0; // Biến đếm chặn warm-up

volatile int cur_alarm_level = 0;   // Trạng thái hiện tại (K-Means)
volatile int pred_alarm_level = 0;  // Trạng thái dự báo tương lai (ML)
volatile int final_alarm_level = 0; // Biến tổng hợp cuối cùng đẩy sang Core 0

// Dữ liệu đã qua tiền xử lý riêng lẻ (Median sạch nhiễu) chia sẻ cho Core 0
volatile float clean_temp = 0.0;
volatile float clean_humid = 0.0;
volatile float clean_mq2 = 0.0;
volatile float clean_mq3 = 0.0;
volatile float clean_mq4 = 0.0;

// Dữ liệu tính toán chia sẻ cho Core 0 gửi lên Google Sheet
volatile float clean_gas_index = 0.0;
volatile float clean_gas_index_pct = 0.0;
volatile float clean_pred_gas_index = 0.0;

// Core 0 doc cum bien tren trong luc core 1 dang ghi. Tung bien float/int doc-ghi
// atomic, nhung ca CUM thi khong: mot row upload co the lay temp cua chu ky nay va
// MQ cua chu ky khac. Toan bo cum duoc day di trong mot critical section o cuoi
// runMachineLearning(), va core 0 copy ra bien cuc bo roi moi dung.
portMUX_TYPE clean_mux = portMUX_INITIALIZER_UNLOCKED;


//==========HELPER FUNCTIONS=========

//0.inital for warm up
void initSensorBuffer(SensorBuffer &buf, float initial_val){

  //5 first raw value
  for(int i=0; i<5; i++){
    buf.raw_history[i]= initial_val;
  }

  //360 first median baseline value
  for(int i=0; i<360; i++){
    buf.median_history[i]=initial_val;
    buf.pct_change_history[i]=0.0;
    buf.zScore_history[i]=0.0;
  }
  buf.last_pct_change =0.0;
}

//1. take lag value from circular array
float getLagValue(const float* history_array ,int lag_steps){
  //take back index (lag_step= thời gian muốn quay về/ thời gian lấy dữ liệu)
  int target_idx = (idx_360 - lag_steps + 360) % 360; // Sửa lỗi trừ index bị âm
  return history_array[target_idx];
}

//2. math logic calculate for preprocessing
float calculateMedian(float raw_val,float *raw_history){
  //1.write the current val to history
  for(int i=0; i<4; i++){
    raw_history[i]=raw_history[i+1];
  }
  raw_history[4]=raw_val;
  
  //2.create backup array(we can't change the history)
  float temp_his[5]; // SỬA: Mảng phải có 5 phần tử
  for(int i=0; i<5; i++){
    temp_his[i]=raw_history[i];
  }

  //3. insertion sort
  for(int i=1; i<5; i++){ // SỬA: Chạy đến <5
    float key=temp_his[i];
    int j=i-1;
    while(j>=0 && temp_his[j]>key){
      temp_his[j+1]=temp_his[j];
      j--;
    }
    temp_his[j+1]=key;
  }

  return temp_his[2];
}

float calculateBaseline(float median_val, float *median_history){
  //moving average algorithm
  //1. update circular array
  median_history[idx_360] = median_val; // Không cộng idx_360 ở đây

  //2. calculate sum of 360val
  float sum=0.0;
  for(int i=0; i<360; i++){
    sum+=median_history[i];
  }

  return sum/360.0;
}

float calculateZscore(float pct_change, float *pct_history){
  //1. update circular array
  pct_history[idx_360]=pct_change; // Lưu vào pct_history thay vì zscore_history
  
  //2.medium (mu)
  float mean=0.0;
  for(int i=0; i<360; i++){
    mean+=pct_history[i];
  }
  mean/=360.0;

  //3.Standard devitation(sigma)
  float sum_sq=0.0;
  for(int i=0; i<360; i++){
    float diff=pct_history[i]-mean;
    sum_sq+=diff*diff;
  }
  float sigma=sqrt(sum_sq/360.0);
  
  //4.return zscore
  return (pct_change-mean)/(sigma+ESP_VAL);
}

float processSensor(float new_val, SensorBuffer &buf){
  //1. median filter
  float median_val = calculateMedian(new_val, buf.raw_history); // Sửa raw_val -> new_val
  
  //2. moving average
  float baseline =  calculateBaseline(median_val, buf.median_history);

  //3. Detrend 
  float detrend = median_val - baseline;

  //4. Percentage change between after detrend and baseline
  float pct_change = (detrend/(baseline + ESP_VAL)) * 100.0;
  buf.last_pct_change=pct_change;

  //5. Running Zscore
  float zscore = calculateZscore(pct_change, buf.pct_change_history); // Truyền pct_change_history
  
  // Lưu Z-score vào đúng mảng của nó để chạy lag
  buf.zScore_history[idx_360] = zscore;

  return zscore;
}

//3. get K-means lable
// Nguong = midpoint cua 4 centroid K-Means (k=4) training tren gas_index_pct TD3:
//   centroid L0..L3 = -3.625 / 0.114 / 5.247 / 34.254  (silhouette 0.678)
//   -> boundary     = -1.8  / 2.7  / 19.8
// Ban cu dung -13.1 / 33.1 / 176.9: 176.9 khong the dat vi ca database chi toi 88.4%,
// va 33.1 la centroid L3 chu khong phai midpoint.
int getKMeansLable(const float& pct){
  int raw_alarm_level = 0;
  if (pct <= -1.8f) {
    raw_alarm_level = 0; // Nhãn L0 (An toàn: <= -1.8%)
  } else if (pct <= 2.7f) {
    raw_alarm_level = 1; // Nhãn L1 (TB: -1.8% -> 2.7%)
  } else if (pct <= 19.8f) {
    raw_alarm_level = 2; // Nhãn L2 (Cao: 2.7% -> 19.8%)
  } else {
    raw_alarm_level = 3; // Nhãn L3 (Rất cao: > 19.8%)
  }
  return raw_alarm_level;
}

//4. debounce filter
int applyDebounce(int raw_state, int &current_state, int &pending_state, int &confirm_count, int n_confirm = 3){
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

//5. extract feature (8 đặc trưng: 4 lags, temp, humid, 2 hours)
void extractFeature(float *X, float hour_sin, float hour_cos, float temp_z, float humid_z){
  const int lags[4] = {0, 1, 6, 18};
  for(int i = 0; i < 4; i++) {
    X[i] = getLagValue(gas_index_buf.zScore_history, lags[i]);
  }
  X[4] = temp_z;
  X[5] = humid_z;
  X[6] = hour_sin;
  X[7] = hour_cos;
}

//6. MOLR Prediction (8 đặc trưng)
// LUU Y: MOLR hoc DELTA y(t+H) - y(t), khong hoc gia tri tuyet doi.
// Nen ket tra cua ham nay la DO LECH, phai cong gas_index_pct hien tai
// o cho goi tru khi dem qua nguong K-Means.
float predictML(float* X) {
  float prediction = bias;
  for (int i = 0; i < 8; i++) {
    prediction += X[i] * w[i];
  }
  return prediction;
}


//========CORE ML PROCESS==========

void runMachineLearning(){

  //0. Khởi tạo mảng khi bật máy
  if(warmup_counter == 0 && !is_warmed_up){
    Serial.println("[AI] initialing... Please waiting!");
    initSensorBuffer(mq2_buf, mSensor[0].analogVal);
    initSensorBuffer(mq3_buf, mSensor[1].analogVal);
    initSensorBuffer(mq4_buf, mSensor[2].analogVal);
    initSensorBuffer(temp_buf, dSensor.temper);
    initSensorBuffer(humid_buf, dSensor.humid);

    float init_gas = ((mSensor[0].analogVal / 4095.0f) + (mSensor[1].analogVal / 4095.0f) + (mSensor[2].analogVal / 4095.0f)) / 3.0f;
    initSensorBuffer(gas_index_buf, init_gas);
  }

  // 1. Tiền xử lý RIÊNG LẺ cho từng cảm biến (Median -> Baseline -> Pct_change -> Zscore)
  float cur_mq2_zscore = processSensor(mSensor[0].analogVal, mq2_buf);
  float cur_mq3_zscore = processSensor(mSensor[1].analogVal, mq3_buf);
  float cur_mq4_zscore = processSensor(mSensor[2].analogVal, mq4_buf);
  float cur_temp_zscore = processSensor(dSensor.temper, temp_buf);
  float cur_humid_zscore = processSensor(dSensor.humid, humid_buf);

  // Lấy dữ liệu đã qua tiền xử lý (Median lọc sạch gai nhiễu) của từng con
  float c_temp = temp_buf.median_history[idx_360];
  float c_humid = humid_buf.median_history[idx_360];
  float c_mq2 = mq2_buf.median_history[idx_360];
  float c_mq3 = mq3_buf.median_history[idx_360];
  float c_mq4 = mq4_buf.median_history[idx_360];

  // 2. Chuẩn hóa Min-Max (0 - 4095) và Early Fusion tính Gas Index từ dữ liệu sạch
  float mq2_norm = c_mq2 / 4095.0f;
  float mq3_norm = c_mq3 / 4095.0f;
  float mq4_norm = c_mq4 / 4095.0f;
  float gas_index = (mq2_norm + mq3_norm + mq4_norm) / 3.0f;

  // 3. Tiền xử lý cho chuỗi đơn biến Gas Index
  float cur_gas_zscore = processSensor(gas_index, gas_index_buf);
  (void)cur_gas_zscore; // z-score cua Gas Index duoc lay lai qua lag trong extractFeature()
  float gas_index_pct = gas_index_buf.last_pct_change;

  // 3. Tính ngay nhãn Hiện tại (Current_Level — debounce n=2, tuc ~20 giay o cadence 10 s)
  int raw_cur_level = getKMeansLable(gas_index_pct);
  int final_state_now = applyDebounce(raw_cur_level, cur_state_now, pend_state_now, count_now, 2);

  // 4. Lấy thời gian thực
  struct tm timeinfo;
  int current_hour = 12;
  if(getLocalTime(&timeinfo)){
    current_hour = timeinfo.tm_hour;
  }
  float hour_sin = sin(2.0 * PI * current_hour / 24.0);
  float hour_cos = cos(2.0 * PI * current_hour / 24.0);

  // 5. Chặn warm-up: baseline MA(360), z-score(360) va lag18 deu can du 360
  //    mau that. 360 x 10s = 60 phut dau may chi bao theo muc hien tai, chua du bao.
  warmup_counter++;
  float c_pred_pct;
  int c_pred_level, c_final_level;
  if (warmup_counter >= WARMUP_SAMPLES) {
    is_warmed_up = true;

    // Trích xuất 8 features
    float features[8];
    extractFeature(features, hour_sin, hour_cos, cur_temp_zscore, cur_humid_zscore);

    // Dự báo MOLR cho 3 phút tới (t+18)
    // predictML() tra ve DELTA, phai cong gas_index_pct hien tai (giong notebook:
    //   y_pred_molr = y_current + delta_pred_molr)
    float pred_pct_t18 = gas_index_pct + predictML(features);
    int raw_pred_level = getKMeansLable(pred_pct_t18);
    int final_state_future = applyDebounce(raw_pred_level, cur_state_future, pend_state_future, count_future, 3);

    c_pred_pct = pred_pct_t18;
    c_pred_level = final_state_future;
    // max() la lua chon an-toan-thuan (thua con hon sot), KHONG phai la ket qua cua
    // do luong: tren TD3 no chi doi output o 0.697% so mau, luon nang muc len, va lam
    // F1 giam 0.9820 -> 0.9707 (cham muc that tai t), level acc 94.43% -> 94.23%
    // (cham muc that tai t+18). Xem check_fused_alarm_path.py.
    c_final_level = max(final_state_now, final_state_future);
  } else {
    // Chưa đủ dữ liệu cho cửa sổ 360 mẫu: lấy dự đoán = giá trị hiện tại
    c_pred_pct = gas_index_pct;
    c_pred_level = final_state_now;
    c_final_level = final_state_now;
  }

  // Day toan bo ket qua sang Core 0 trong mot critical section: neu khong, Core 0
  // co the doc mot nua cua chu ky nay va mot nua cua chu ky khac.
  taskENTER_CRITICAL(&clean_mux);
  clean_temp = c_temp;
  clean_humid = c_humid;
  clean_mq2 = c_mq2;
  clean_mq3 = c_mq3;
  clean_mq4 = c_mq4;
  clean_gas_index = gas_index;
  clean_gas_index_pct = gas_index_pct;
  clean_pred_gas_index = c_pred_pct;
  cur_alarm_level = final_state_now;
  pred_alarm_level = c_pred_level;
  final_alarm_level = c_final_level;
  taskEXIT_CRITICAL(&clean_mux);

  // DUY NHẤT 1 LẦN TĂNG ĐỒNG HỒ CHUNG Ở CUỐI HÀM
  idx_360 = (idx_360 + 1) % 360;

  // Debug Output
  Serial.print("Gas_Index: "); Serial.print(gas_index, 4);
  Serial.print(" | Cur_%: "); Serial.print(gas_index_pct, 2);
  Serial.print(" | Pred_%: "); Serial.print(clean_pred_gas_index, 2);
  Serial.print(" | Cur_L: L"); Serial.print(cur_alarm_level);
  Serial.print(" | Pred_L: L"); Serial.println(pred_alarm_level);
}