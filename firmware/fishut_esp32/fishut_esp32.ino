#include <Arduino.h>
#include <Wire.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <math.h>
#include "pins.h"

constexpr uint32_t SAMPLE_MS = 2000;
constexpr int ADC_SAMPLES = 32;
constexpr float GRAVITY = 9.80665f;
OneWire oneWire(WATER_TEMP_PIN);
DallasTemperature temperature(&oneWire);
uint8_t mpuAddress = 0;
uint8_t mpuIdentity = 0;
uint32_t nextSample = 0;

bool writeMpu(uint8_t address, uint8_t reg, uint8_t value) {
  Wire.beginTransmission(address);
  Wire.write(reg);
  Wire.write(value);
  return Wire.endTransmission() == 0;
}

bool readMpu(uint8_t address, uint8_t reg, uint8_t *buffer, size_t length) {
  Wire.beginTransmission(address);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(address, length, true) != length) {
    while (Wire.available()) Wire.read();
    return false;
  }
  for (size_t i = 0; i < length; ++i) buffer[i] = Wire.read();
  return true;
}

bool initMpu() {
  bool acknowledged = false;
  for (uint8_t address : {0x68, 0x69}) {
    Wire.beginTransmission(address);
    if (Wire.endTransmission() != 0) continue;
    acknowledged = true;
    uint8_t id = 0;
    if (!readMpu(address, 0x75, &id, 1)) {
      Serial.printf("MPU address 0x%02X acknowledged but register read failed\n", address);
      continue;
    }
    Serial.printf("MPU address 0x%02X identity 0x%02X\n", address, id);
    if ((id & 0x7E) != 0x68 && id != 0x70) continue;
    // Wake, select PLL, enable low-pass filtering, use ±2g and ±250°/s.
    if (writeMpu(address, 0x6B, 0x01) &&
        writeMpu(address, 0x1A, 0x03) &&
        writeMpu(address, 0x19, 0x09) &&
        writeMpu(address, 0x1B, 0x00) &&
        writeMpu(address, 0x1C, 0x00)) {
      mpuAddress = address;
      mpuIdentity = id;
      delay(100);
      return true;
    }
  }
  if (!acknowledged) Serial.println("MPU I2C no response at 0x68 or 0x69");
  mpuAddress = 0;
  return false;
}

int16_t signedWord(const uint8_t *bytes) {
  return static_cast<int16_t>((uint16_t(bytes[0]) << 8) | bytes[1]);
}

void printMotion() {
  if (!mpuAddress && !initMpu()) {
    Serial.println("MPU6050 unavailable");
    return;
  }
  uint8_t sample[14];
  if (!readMpu(mpuAddress, 0x3B, sample, sizeof(sample))) {
    mpuAddress = 0;
    Serial.println("MPU6050 read failed");
    return;
  }
  const float ax = signedWord(sample) * GRAVITY / 16384.0f;
  const float ay = signedWord(sample + 2) * GRAVITY / 16384.0f;
  const float az = signedWord(sample + 4) * GRAVITY / 16384.0f;
  const float gx = signedWord(sample + 8) / 131.0f;
  const float gy = signedWord(sample + 10) / 131.0f;
  const float gz = signedWord(sample + 12) / 131.0f;
  Serial.printf("Acceleration X: %.3f m/s2\nAcceleration Y: %.3f m/s2\nAcceleration Z: %.3f m/s2\n", ax, ay, az);
  Serial.printf("Gyroscope X: %.3f deg/s\nGyroscope Y: %.3f deg/s\nGyroscope Z: %.3f deg/s\n", gx, gy, gz);
  const float mpuTemp = mpuIdentity == 0x70
      ? signedWord(sample + 6)/333.87f + 21.0f
      : signedWord(sample + 6)/340.0f + 36.53f;
  Serial.printf("MPU Temperature: %.2f C\n", mpuTemp);
}

void printAnalog(const char *label, int pin, float dividerRatio) {
  uint32_t raw = 0;
  uint32_t millivolts = 0;
  for (int i = 0; i < ADC_SAMPLES; i++) {
    raw += analogRead(pin);
    millivolts += analogReadMilliVolts(pin);
    delay(2);
  }
  Serial.printf("%s Raw: %.1f\n", label, float(raw)/ADC_SAMPLES);
  // ADC rail readings indicate a saturated or disconnected sensor. Avoid
  // publishing an apparently calibrated voltage from a saturated converter.
  if (raw / ADC_SAMPLES >= 4090) {
    Serial.printf("%s ADC saturated\n", label);
    return;
  }
  Serial.printf("%s Voltage: %.4f V\n", label,
                millivolts * dividerRatio / (ADC_SAMPLES * 1000.0f));
}

void setup() {
  // The original relay module is active-low. Set latch HIGH before enabling
  // each output, and leave all four in the original OFF state.
  for (int pin : RELAY_PINS) {
    digitalWrite(pin, HIGH);
    pinMode(pin, OUTPUT);
  }
  Serial.begin(115200);
  delay(300);
  Serial.println("FISHUT ESP32 firmware v1");
  analogReadResolution(12);
  analogSetPinAttenuation(PH_ADC_PIN, ADC_11db);
  analogSetPinAttenuation(TURBIDITY_ADC_PIN, ADC_11db);
  analogSetPinAttenuation(DO_ADC_PIN, ADC_11db);
  Wire.begin(MPU_SDA_PIN, MPU_SCL_PIN);
  Wire.setClock(100000);
  Wire.setTimeOut(50);
  initMpu();
  temperature.begin();
  temperature.setResolution(12);
  temperature.setWaitForConversion(false);
  temperature.requestTemperatures();
  nextSample = millis() + SAMPLE_MS;
}

void loop() {
  if (int32_t(millis() - nextSample) < 0) {
    delay(10);
    return;
  }
  nextSample += SAMPLE_MS;
  Serial.println("========== FISHUT LIVE DATA ==========");
  float celsius = temperature.getTempCByIndex(0);
  if (isfinite(celsius) && celsius != DEVICE_DISCONNECTED_C && celsius != 85.0f
      && celsius >= -55.0f && celsius <= 125.0f) {
    Serial.printf("Water Temperature: %.2f C\n", celsius);
  } else {
    Serial.println("Water temperature unavailable");
    temperature.begin();  // rediscover a probe after reconnecting
    temperature.setWaitForConversion(false);
  }
  temperature.requestTemperatures();
  printAnalog("Turbidity", TURBIDITY_ADC_PIN, TURBIDITY_VOLTAGE_RATIO);
  printAnalog("pH", PH_ADC_PIN, PH_VOLTAGE_RATIO);
  printAnalog("DO", DO_ADC_PIN, DO_VOLTAGE_RATIO);
  printMotion();
  for (size_t i = 0; i < sizeof(RELAY_PINS)/sizeof(RELAY_PINS[0]); i++) {
    Serial.printf("Relay %u: OFF\n", unsigned(i+1));
  }
  Serial.println("======================================");
}
