/*
  SIZZLE SENSE - solar-cell light sensor node (ESP32, Arduino IDE)
  ----------------------------------------------------------------
  Replaces the expensive pyranometer with a small solar cell (a 5-6 V, 1-2 W PV panel).
  A solar cell is close to a "current source" proportional to sunlight, so if we put a low-value
  SHUNT RESISTOR across it, the voltage over the resistor is proportional to the solar intensity.
  The ADS1115 measures that voltage (millivolts) and this sketch posts it to your Sizzle Sense
  server every 10 s. The SERVER converts millivolts to W/m2 with a calibration factor, so you can
  calibrate from the dashboard and never need to re-flash this board.
  Three LEDs show the level next to the cooker (green = high, yellow = medium, red = low).

  PARTS
    ESP32 dev board
    Small solar panel, 5-6 V, 1-2 W (look at the label for the short-circuit current "Isc")
    Shunt resistor, 1 %, 0.5 W or more, value chosen below (about 0.15 V / Isc)
    ADS1115 16-bit ADC board
    3 LEDs + 3 x 220 ohm resistors

  CHOOSE THE SHUNT RESISTOR
    R = 0.15 V / Isc            (Isc in amps, on the panel label or datasheet, at full sun)
      Isc 0.10 A -> 1.5 ohm     Isc 0.22 A -> 0.68 ohm     Isc 0.40 A -> 0.39 ohm
    In full sun the shunt then shows about 150 mV: well inside the ADS1115 range (+/-512 mV) and
    the cell works almost at short circuit, where its output is proportional to the light.
    With that choice the default factor is 6.67 W/m2 per mV for any panel.

  WIRING
    Panel (+) -> ADS1115 A0           Panel (-) -> ADS1115 A1 and ESP32 GND
    Shunt resistor soldered between the panel (+) wire and the panel (-) wire, close to the ADS1115
    (so the ONLY voltage the electronics ever see is the ~0.15 V across the shunt: nothing dangerous)
    ADS1115:  VDD -> 3V3, GND -> GND, SDA -> GPIO21, SCL -> GPIO22
    LEDs: green -> GPIO25, yellow -> GPIO26, red -> GPIO27 (each through 220 ohm to GND)
    Use short, thick wires between panel and shunt (long thin wires add resistance and error).

  BEFORE YOU UPLOAD
    1. Arduino IDE -> Library Manager -> install "Adafruit ADS1X15".
    2. Fill in WIFI_SSID, WIFI_PASS.
    3. Open your cooker page -> "Sensor and testing" and copy the address and the device key
       into SENSOR_URL and DEVICE_KEY below.
    4. Set SHUNT_OHMS and CELL_ISC_A to your parts (only used for the serial monitor / LEDs while
       offline; the server does the real conversion).

  CALIBRATION (once, on a clear day around noon)
    Mount the panel flat, facing the sky, in the same place and tilt as the cooker's collector,
    with nothing shading it. When the dashboard shows "solar cell (live)", type the true W/m2 from
    a reference (a borrowed pyranometer or a weather service) into the calibration box and press
    "Calibrate". Done. Re-check it every few months, and after wiping dust off the panel.

  NOTES
    - https:// addresses (Vercel, Render ...) work; the sketch does not check the server
      certificate (setInsecure). For production, pin the server's root certificate instead.
    - The server ignores a reading older than 2 minutes and the dashboard then shows "no sensor",
      so it never shows stale sunlight if this node loses power.
    - A hot panel reads about 0.05 % higher per degree C: negligible for cooking advice.
    - Keep SOLAR_HIGH / SOLAR_LOW equal to the server's SOLAR_HIGH_WM2 / SOLAR_LOW_WM2.
    - A solar panel is not a precision instrument: expect +/-5-10 % once calibrated, which is plenty
      for "good time to cook / wait" advice.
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

const float SHUNT_OHMS  = 0.68;         // the resistor across the panel
const float CELL_ISC_A  = 0.22;         // short-circuit current from the panel label (full sun)
const float OFFSET_MV   = 0.0;          // zero offset: cover the panel, read the serial monitor, enter the dark value here
const float SOLAR_HIGH  = 600.0;        // W/m2 and above: good time to cook
const float SOLAR_LOW   = 300.0;        // below this: too weak for hard food
const unsigned long SEND_EVERY_MS = 10000;

const uint8_t LED_GREEN = 25, LED_YELLOW = 26, LED_RED = 27;

// W/m2 per millivolt used ONLY for the LEDs and serial monitor until the server answers
const float LOCAL_WM2_PER_MV = 1.0 / (CELL_ISC_A * SHUNT_OHMS);

Adafruit_ADS1115 ads;
unsigned long lastSend = 0;
int serverLevel = 0;                    // 0 = unknown, 1 = LOW, 2 = MEDIUM, 3 = HIGH (from the server)
unsigned long serverLevelAt = 0;

// Average 16 samples of the voltage across the shunt, in millivolts (never below 0).
float readShuntMv() {
  float sum = 0;
  const int samples = 16;
  for (int i = 0; i < samples; i++) {
    int16_t raw = ads.readADC_Differential_0_1();
    sum += ads.computeVolts(raw) * 1000.0;        // volts -> millivolts
    delay(10);
  }
  float mv = sum / samples - OFFSET_MV;
  return mv < 0 ? 0 : mv;                         // night-time noise can read slightly negative
}

void showLevel(int level) {                       // 1 = LOW, 2 = MEDIUM, 3 = HIGH
  digitalWrite(LED_GREEN,  level == 3);
  digitalWrite(LED_YELLOW, level == 2);
  digitalWrite(LED_RED,    level == 1);
}

int localLevel(float wm2) {
  return wm2 >= SOLAR_HIGH ? 3 : (wm2 < SOLAR_LOW ? 1 : 2);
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

// The server answers {"ok": true, "level": "HIGH", ...}: use its level (it knows the calibration).
void readServerLevel(const String& reply) {
  int i = reply.indexOf("\"level\"");
  if (i < 0) return;
  String part = reply.substring(i, min((int)reply.length(), i + 24));
  if      (part.indexOf("HIGH")   >= 0) serverLevel = 3;
  else if (part.indexOf("MEDIUM") >= 0) serverLevel = 2;
  else if (part.indexOf("LOW")    >= 0) serverLevel = 1;
  else return;
  serverLevelAt = millis();
}

bool postReading(float mv) {
  if (WiFi.status() != WL_CONNECTED) return false;

  String body = String("{\"mv\":") + String(mv, 2) + "}";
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
  if (code == 400) Serial.println("  server refused the value: " + http.getString());
  if (code == 200) {
    String reply = http.getString();
    Serial.println("  server says: " + reply);
    readServerLevel(reply);
  }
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
  ads.setGain(GAIN_EIGHT);        // +/-0.512 V range: 0.0156 mV per step, fits the ~150 mV shunt signal
  connectWifi();
}

void loop() {
  float mv = readShuntMv();
  float wm2 = mv * LOCAL_WM2_PER_MV;

  if (mv > 480.0) Serial.println("WARNING: shunt voltage near the ADS1115 limit - use a smaller shunt resistor");

  bool serverFresh = serverLevel && (millis() - serverLevelAt < 25000UL);
  showLevel(serverFresh ? serverLevel : localLevel(wm2));

  if (millis() - lastSend >= SEND_EVERY_MS) {
    lastSend = millis();
    connectWifi();
    Serial.printf("Shunt: %.2f mV  (about %.0f W/m2 with the local factor)\n", mv, wm2);
    postReading(mv);
  }
  delay(500);
}
