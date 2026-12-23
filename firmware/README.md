# FISHUT ESP32 firmware

The Arduino sketch communicates over USB at 115200 baud and reports a measurement block every two seconds. The Windows serial bridge on COM7 averages and forwards the expected labels to the Fedora backend.

## Wiring

The assignments in `fishut_esp32/pins.h` match the original ESP32-WROOM-32 sketch supplied by the project owner.

| Signal | Default GPIO |
| --- | --- |
| DS18B20 data | 4 |
| pH analog output | 35 (ADC1) |
| Turbidity analog output | 34 (ADC1) |
| Dissolved oxygen analog output | 32 (ADC1) |
| MPU6050 SDA | 21 |
| MPU6050 SCL | 22 |
| Relay 1–4, active-low | 25, 26, 27, 14 |

All grounds must be common. DS18B20 data needs a pull-up to 3.3 V (typically 4.7 kΩ). Ensure the MPU6050 I2C pull-ups use 3.3 V. ESP32 ADC inputs must stay within the board's 3.3 V domain. Use a suitable voltage divider for a sensor module whose analog output can exceed the ADC input range. Set the corresponding voltage ratio in `pins.h` if using a divider.

Voltage readings use the ESP32's calibrated ADC millivolt conversion. The backend requires reference measurements to convert voltage into pH, NTU and dissolved oxygen in mg/L. All four relays are initialized OFF as in the original firmware.

## Build and upload

With PlatformIO installed, run from the repository root:

```powershell
pio run -d firmware
pio run -d firmware -t upload --upload-port COM7
```

Close the serial bridge before uploading, then resume it using the sensor node. The Arduino IDE can also open `fishut_esp32/fishut_esp32.ino` with the ESP32 board core and the OneWire and DallasTemperature libraries installed.

The DS18B20 and MPU6050 omit their measurements when communication fails. ADC channels omit voltage on saturation. A valid voltage alone cannot prove an analog probe is connected or calibrated.
