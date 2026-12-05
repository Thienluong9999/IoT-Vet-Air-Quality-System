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
DHT_DATA dSensor={0,0,5};
#define DHTTYPE DHT11
DHT dht(dSensor.PIN,DHTTYPE);

//MQ config
struct MQ_DATA{
  volatile float analogVal;
  const uint8_t PIN;
};
MQ_DATA mSensor[3]={{0,33},{0,34},{0,35}}; //MQ2,3,4

TaskHandle_t TaskCloud;


void setup() {
  Serial.begin(115200);
  dht.begin();

  //=====setup WiFi========
  WiFiManager wm;

  //turn on this if you want to clear old AP
  wm.resetSettings();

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

  if(!isnan(t) && !isnan(h)){
    dSensor.temper=t;
    dSensor.humid=h;
  }
  mSensor[0].analogVal = analogRead(33); //MQ2
  mSensor[1].analogVal = analogRead(34); //MQ3
  mSensor[2].analogVal = analogRead(35); //MQ4

  //call ML to predict
  runMachineLearning();

  delay(1000);

}
