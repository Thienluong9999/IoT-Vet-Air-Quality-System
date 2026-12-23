//=====tab 1 full code ====
#include<Arduino.h>
#include<WiFi.h>
#include<HTTPClient.h>  //STA lib
#include<WiFiManager.h>  //AP lib
#include<WiFiClientSecure.h> //TSL lib
#include "DHT.h"


//===========global variable==============
//DHT11 config
struct DHT_DATA{
  volatile float temper;
  volatile float humid;
  const uint8_t PIN;
};
// Khoi tao o tam chuan hoa (30C, 60% RH) de neu lan doc DHT11 dau tien bi loi
// thi khong day gia tri gia 0/0 vao ML_core1.ino (van tang dht_fail_streak canh bao).
DHT_DATA dSensor={30.0f,60.0f,5};
#define DHTTYPE DHT11
DHT dht(dSensor.PIN,DHTTYPE);

//MQ config
struct MQ_DATA{
  volatile float analogVal;
  const uint8_t PIN;
};
MQ_DATA mSensor[3]={{0,33},{0,34},{0,35}}; //MQ2,3,4

TaskHandle_t TaskCloud;

// So lan doc DHT11 tra ve NaN lien tiep. Du lieu train (TD3) co mot doan humidity
// dung im mot gia tri 3,641 mau = 10.1 gio ma khong co dau hieu nao, vi code cu
// giu gia tri cu roi van upload. Bien nay khong doi schema cua Sheet, chi de canh
// bao tren Serial khi cam bien chet.
volatile unsigned long dht_fail_streak = 0;

// Chu ky lay mau 10s (TD1/TD3 median gap = 10.0 giay). ML_core1.ino gop 3 mau
// thanh 1 buoc 30s = resample("30s") cua notebook; doi nhip thi doi PIPE_ACCUM.
#define SAMPLE_PERIOD_MS 10000UL


void setup() {
  Serial.begin(115200);
  dht.begin();

  // Toan bo pipeline chia ADC cho 4095, nen do phan giai va dai dien ap phai dat
  // tuong minh: mac dinh cua chung doi theo version core (ADC_0db o core 1.x,
  // ADC_11db tu core 2.x) va doi dai dien ap la doi thang do cua ca mo hinh.
  // MQ2/MQ3/MQ4 o GPIO33/34/35 = ADC1_CH5/CH6/CH7, cung ADC1 nen khong xung WiFi.
  analogReadResolution(12);
  analogSetAttenuation(ADC_11db);

  //=====setup WiFi========
  WiFiManager wm;

  //Xoa mang WiFi da luu de bat lai AP. Giu lai thi ESP32 tu vao mang cu,
  //nen chi bat khi thuc su muon cap nhat lai WiFi.
  //wm.resetSettings();

  Serial.println("Initial Acces point...");
  bool res=wm.autoConnect("ESP32_AirQuality", "12345678");

  if(!res){
    Serial.println("Fail to inital AP!, Rebooting ESP32...");
    delay(3000);
    ESP.restart();
  }else{
    Serial.println("\nWiFi done!");
    Serial.print("IP address: ");
    Serial.println(WiFi.localIP());
  }

  //========setup time=========
  // 7 * 3600 là múi giờ GMT+7 (Việt Nam), 0 là không có giờ mùa hè
  configTime(7 * 3600, 0, "pool.ntp.org", "time.nist.gov");

  //Initial core0 to send data
  xTaskCreatePinnedToCore(TaskCloudCode,"TaskCloud",10000, NULL,1,&TaskCloud,0);
}

//run on core 1
void loop() {
  //read sensor data
  float t=dht.readTemperature();
  float h=dht.readHumidity();

  // Khong duoc chi check NaN. Doc hong cua DHT11 tra ve 0/0 (8 row nhu vay trong
  // Dashboard/database, ke ca row dau tien ngay 03/09) hoac muoi that nhu humid=5
  // o row cuoi ngay 09/11 tru khi may im lang - ma isnan(0.0) = false nen no lot
  // qua roi duoc giu lai nhu gia tri that. Rang vat ly cua DHT11 la 0-50 do C va
  // 20-95% RH, cung nguong ma MLTrain_Notebook/.../audit_dataset.py dung.
  if(t>=0.0f && t<=50.0f && h>=20.0f && h<=95.0f){
    dSensor.temper=t;
    dSensor.humid=h;
    dht_fail_streak=0;
  }else{
    // Van phai giu gia tri cu: neu bo mau nay thi index cua buffer lech voi 3 con MQ,
    // va mot cam bien treo thi z-score tu ve 0 dung nhu pipeline train da lam.
    // Chi them canh bao de khong ai phai doan nhu trong TD3 nua.
    dht_fail_streak = dht_fail_streak + 1;
    if(dht_fail_streak==1 || dht_fail_streak%36==0){
      Serial.print("[DHT] read FAILED, holding last value. streak=");
      Serial.print(dht_fail_streak);
      Serial.print(" (~");
      Serial.print(dht_fail_streak*SAMPLE_PERIOD_MS/60000UL);
      Serial.println(" min stale)");
    }
  }
  for(int i=0;i<3;i++){
    mSensor[i].analogVal = analogRead(mSensor[i].PIN);
  }

  //call ML to predict
  runMachineLearning();

  // Giu nhip lay mau 10s on dinh (bu thoi gian doc DHT/chay ML, tranh troi chu ky)
  static unsigned long next_sample_ms = 0;
  unsigned long now_ms = millis();
  if (next_sample_ms == 0) next_sample_ms = now_ms + SAMPLE_PERIOD_MS;
  else next_sample_ms += SAMPLE_PERIOD_MS;
  long wait_ms = (long)(next_sample_ms - now_ms);
  if (wait_ms > 0) {
    delay((unsigned long)wait_ms);
  } else if (wait_ms < -(long)SAMPLE_PERIOD_MS) {
    // Bi stall qua lau -> dat lai moc tranh chay don dập
    next_sample_ms = now_ms + SAMPLE_PERIOD_MS;
  }

}
