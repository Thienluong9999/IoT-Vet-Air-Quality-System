//--- Tab 2: Cloud_Core0.ino----
#include<Arduino.h>
#include<HTTPClient.h>
#include<WiFiClientSecure.h>

// Thay bằng URL script thật của mày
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

void TaskCloudCode(void *pvParameters){
  while(true){
    if(WiFi.status() == WL_CONNECTED){
      Serial.println("\n[Core 0] Sending data to Google sheet...");

      //====TLS install & connecting to GG Sheet====
      WiFiClientSecure client;
      
      // ESP32 dùng lệnh này để kết nối HTTPS không cần xác thực chứng chỉ rườm rà (Google Sheets hay đổi chứng chỉ)
      client.setInsecure(); 

      HTTPClient httpGG;
      String urlGG= ggScript +
                    "?temp=" + String(clean_temp, 2) +
                    "&humid=" + String(clean_humid, 2) +
                    "&mq2_raw=" + String((int)round(clean_mq2)) +
                    "&mq3_raw=" + String((int)round(clean_mq3)) +
                    "&mq4_raw=" + String((int)round(clean_mq4)) +
                    "&gas_index=" + String(clean_gas_index, 4) +
                    "&gas_index_pct=" + String(clean_gas_index_pct, 2) +
                    "&pred_gas_index=" + String(clean_pred_gas_index, 2) +
                    "&cur_level=L" + String(cur_alarm_level) +
                    "&pred_level=L" + String(pred_alarm_level);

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

    delay(15000); // Đã thêm dấu chấm phẩy bị thiếu
  }
}