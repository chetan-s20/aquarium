#pragma once

// Pin assignments from the original FISHUT ESP32-WROOM-32 sketch.
constexpr int WATER_TEMP_PIN = 4;
constexpr int PH_ADC_PIN = 35;
constexpr int TURBIDITY_ADC_PIN = 34;
constexpr int DO_ADC_PIN = 32;
constexpr int MPU_SDA_PIN = 21;
constexpr int MPU_SCL_PIN = 22;
constexpr int RELAY_PINS[] = {25, 26, 27, 14};

// Voltage at the sensor's output divided by voltage at the ADC input.
// Use the measured divider ratio if a divider is fitted.
constexpr float PH_VOLTAGE_RATIO = 1.0f;
constexpr float TURBIDITY_VOLTAGE_RATIO = 1.0f;
constexpr float DO_VOLTAGE_RATIO = 1.0f;
