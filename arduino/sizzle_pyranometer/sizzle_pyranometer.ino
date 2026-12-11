/*
  SIZZLE SENSE - pyranometer node (ESP32, Arduino IDE)
  ----------------------------------------------------
  Measures solar intensity (W/m2) and posts it to your Sizzle Sense server every 10 s.
  The dashboard then shows the live value and the advice message:
    high sun -> "please cook"      low sun -> "do not cook hard food (beans, maize, cassava)"
  Three LEDs show the same level next to the cooker (green = high, yellow = medium, red = low).

  PARTS
    ESP32 dev board
    Pyranometer with a millivolt output (e.g. Apogee SP-110 type, ~0.2 mV per W/m2)
    ADS1115 16-bit ADC board (the ESP32's own ADC is too coarse for a 0-250 mV signal)
    3 LEDs + 3 x 220 ohm resistors

  WIRING
    ADS1115:  VDD -> 3V3, GND -> GND, SDA -> GPIO21, SCL -> GPIO22
    Pyranometer signal (+) -> ADS1115 A0, signal (-) -> ADS1115 A1 (differential input)
    LEDs: green -> GPIO25, yellow -> GPIO26, red -> GPIO27 (each through 220 ohm to GND)

  BEFORE YOU UPLOAD
    1. Arduino IDE -> Library Manager -> install "Adafruit ADS1X15".
    2. Fill in WIFI_SSID, WIFI_PASS.
    3. Open your cooker page -> "Connect the real pyranometer" and copy the address and the
       device key into SENSOR_URL and DEVICE_KEY below.
    4. Calibrate WM2_PER_MV with your sensor's datasheet (W/m2 per millivolt) or against a
       reference pyranometer. 5.0 fits a sensor rated 0.2 mV per W/m2.

  NOTES
    - https:// addresses (Vercel, Render ...) work; the sketch does not check the server
      certificate (setInsecure). For production, pin the server's root certificate instead.
    - The server ignores a reading older than 2 minutes and falls back to a simulated sun,
      so the dashboard never shows stale sunlight if this node loses power.
    - Keep SOLAR_HIGH / SOLAR_LOW equal to the server's SOLAR_HIGH_WM2 / SOLAR_LOW_WM2.
*/

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <Wire.h>
#include <Adafruit_ADS1X15.h>

// ---------- your settings ----------
const char* WIFI_SSID  = "YOUR_WIFI";
const char* WIFI_PASS  = "YOUR_PASSWORD";
const char* SENSOR_URL = "https://your-app.vercel.app/c/1/api/sensor";   // copy from the cooker page
const char* DEVICE_KEY = "PASTE_DEVICE_KEY_HERE";                        // copy from the cooker page

const float WM2_PER_MV = 5.0;           // calibration: W/m2 per millivolt of sensor output
const float SOLAR_HIGH = 600.0;         // W/m2 and above: good time to cook
const float SOLAR_LOW  = 300.0;         // below this: too weak for hard food
const unsigned long SEND_EVERY_MS = 10000;

const uint8_t LED_GREEN = 25, LED_YELLOW = 26, LED_RED = 27;

Adafruit_ADS1115 ads;
unsigned long lastSend = 0;

float readSolarWm2() {
  float mvSum = 0;
  const int samples = 16;
  for (int i = 0; i < samples; i++) {
    int16_t raw = ads.readADC_Differential_0_1();
    mvSum += ads.computeVolts(raw) * 1000.0;      // volts -> millivolts
    delay(10);
  }
  float wm2 = (mvSum / samples) * WM2_PER_MV;
  return wm2 < 0 ? 0 : wm2;                       // night-time noise can read slightly negative
}

void showLevel(float w) {
  digitalWrite(LED_GREEN,  w >= SOLAR_HIGH);
  digitalWrite(LED_RED,    w <  SOLAR_LOW);
  digitalWrite(LED_YELLOW, w >= SOLAR_LOW && w < SOLAR_HIGH);
}

void connectWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.print("Wi-Fi ");
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  unsigned long t = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t < 15000) { delay(300); Serial.print("."); }
  Serial.println(WiFi.status() == WL_CONNECTED ? " connected" : " FAILED (will retry)");
}

bool postReading(float w) {
  if (WiFi.status() != WL_CONNECTED) return false;

  String body = String("{\"solar\":") + String((int)(w + 0.5)) + "}";
  HTTPClient http;
  WiFiClientSecure secure;
  WiFiClient plain;
  bool https = String(SENSOR_URL).startsWith("https");
  if (https) { secure.setInsecure(); http.begin(secure, SENSOR_URL); }   // see NOTES above
  else       { http.begin(plain, SENSOR_URL); }
  http.setTimeout(8000);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Key", DEVICE_KEY);

  int code = http.POST(body);
  Serial.printf("POST %s -> HTTP %d\n", body.c_str(), code);
  if (code == 401) Serial.println("  wrong cooker number or device key - copy them again from the cooker page");
  if (code == 200) Serial.println("  server says: " + http.getString());
  http.end();
  return code == 200;
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_GREEN, OUTPUT); pinMode(LED_YELLOW, OUTPUT); pinMode(LED_RED, OUTPUT);

  Wire.begin(21, 22);
  if (!ads.begin()) {
    Serial.println("ADS1115 not found - check SDA/SCL wiring");
    while (true) { digitalWrite(LED_RED, !digitalRead(LED_RED)); delay(200); }   // blink red = hardware fault
  }
  ads.setGain(GAIN_EIGHT);        // +/-0.512 V range: 0.0156 mV per step, fits a 0-250 mV sensor
  connectWifi();
}

void loop() {
  static float w = 0;
  w = readSolarWm2();
  showLevel(w);

  if (millis() - lastSend >= SEND_EVERY_MS) {
    lastSend = millis();
    connectWifi();
    Serial.printf("Solar intensity: %.0f W/m2\n", w);
    postReading(w);
  }
  delay(500);
}
