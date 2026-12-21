//--- Tab 2: Cloud_Core0.ino----
#include<Arduino.h>
#include<HTTPClient.h>
#include<WiFiClientSecure.h>

// Thay bằng URL script 
String ggScript = "https://script.google.com/macros/s/AKfycbyoXuWZRq_a250ngq7ia71ArqfsjTdUZ0dMJaFdk6qsQl_4ARchVsQsivBWigYvWZYEdA/exec"; 

// Lấy biến alarm và dữ liệu tính toán từ Core 1
extern volatile int cur_alarm_level;
extern volatile int pred_alarm_level;
extern volatile int final_alarm_level; 
extern volatile float clean_temp;
extern volatile float clean_humid;
extern volatile float clean_mq2;
extern volatile float clean_mq3;
extern volatile float clean_mq4;
extern volatile float clean_gas_index;
extern volatile float clean_gas_index_pct;
extern volatile float clean_pred_gas_index;
extern volatile unsigned long clean_seq;
extern portMUX_TYPE clean_mux;
extern volatile unsigned long dht_fail_streak;

void TaskCloudCode(void *pvParameters){
  unsigned long last_seq = 0;
  while(true){
    // Chi upload khi Core 1 vua chot 1 buoc 30s moi (clean_seq tang) -> khong gui trung
    if(clean_seq == last_seq){
      delay(500);
      continue;
    }
    last_seq = clean_seq;
    if(WiFi.status() == WL_CONNECTED){
      Serial.println("\n[Core 0] Sending data to Google sheet...");

      // Copy ca cum ra bien cuc bo trong mot critical section. Doc truc tiep tung
      // volatile thi moi gia tri rieng le deu atomic, nhung ca bo thi khong: Core 1
      // co the ghi chen vao giua hai lan doc va row upload se tron hai chu ky lay mau.
      float s_temp, s_humid, s_mq2, s_mq3, s_mq4, s_gas, s_gas_pct, s_pred;
      int s_cur_level, s_pred_level;
      taskENTER_CRITICAL(&clean_mux);
      s_temp = clean_temp;
      s_humid = clean_humid;
      s_mq2 = clean_mq2;
      s_mq3 = clean_mq3;
      s_mq4 = clean_mq4;
      s_gas = clean_gas_index;
      s_gas_pct = clean_gas_index_pct;
      s_pred = clean_pred_gas_index;
      s_cur_level = cur_alarm_level;
      s_pred_level = pred_alarm_level;
      taskEXIT_CRITICAL(&clean_mux);

      unsigned long s_dht_fail = dht_fail_streak;
      if(s_dht_fail > 0){
        Serial.print("[CORE 0] WARNING: DHT11 stale for ");
        Serial.print(s_dht_fail);
        Serial.println(" consecutive samples - temp/humid below are held values.");
      }

      //====TLS install & connecting to GG Sheet====
      WiFiClientSecure client;
      
      // ESP32 dùng lệnh này để kết nối HTTPS không cần xác thực chứng chỉ rườm rà (Google Sheets hay đổi chứng chỉ)
      client.setInsecure(); 

      HTTPClient httpGG;
      String urlGG= ggScript +
                    "?temp=" + String(s_temp, 2) +
                    "&humid=" + String(s_humid, 2) +
                    "&mq2_raw=" + String((int)round(s_mq2)) +
                    "&mq3_raw=" + String((int)round(s_mq3)) +
                    "&mq4_raw=" + String((int)round(s_mq4)) +
                    "&gas_index=" + String(s_gas, 4) +
                    "&gas_index_pct=" + String(s_gas_pct, 2) +
                    "&pred_gas_index=" + String(s_pred, 2) +
                    "&cur_level=L" + String(s_cur_level) +
                    "&pred_level=L" + String(s_pred_level);

      httpGG.begin(client, urlGG);
      httpGG.setFollowRedirects(HTTPC_STRICT_FOLLOW_REDIRECTS);

      int httpCodeGG = httpGG.GET();
      if(httpCodeGG == 200){
        Serial.println("[CORE 0] GG Sheet OK!");
      } else{
        Serial.println("[CORE 0] GG Sheet ERR: "+String(httpCodeGG));
      }
      httpGG.end();
    } else {
      Serial.println("\n[Core 0] WiFi not connected, waiting for connection...");
    }
  }
}