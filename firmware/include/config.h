#ifndef CONFIG_H
#define CONFIG_H

// ==========================================
// 1. ĐỊNH DANH THIẾT BỊ & GIAO TIẾP SERIAL
// ==========================================
#define DEVICE_ID               "YoloUNO_Room1"
#define FIRMWARE_VERSION        "2.0.0"
#define SERIAL_BAUD_RATE        115200

// ==========================================
// 2. SƠ ĐỒ PHÂN CHÂN GROVE (YOLO UNO ESP32-S3)
// ==========================================
// Bus I2C dùng chung (Cổng Đỏ I2C1, I2C2)
#define I2C_SDA_PIN             11
#define I2C_SCL_PIN             12
#define DHT20_I2C_ADDR          0x38
#define LCD_I2C_ADDR            0x27    // Có thể đổi thành 0x3F nếu LCD dùng chip PCF8574A
#define LCD_COLS                16
#define LCD_ROWS                2

// Cảm biến Analog (Cổng Vàng A1-A0)
#define LIGHT_SENSOR_PIN        1       // A0 -> GPIO 1
#define LIGHT_SAMPLE_COUNT      8

// Khối Chấp hành & Hiển thị Digital (Cổng Trắng)
#define FAN_PIN                 6       // D4-D3 -> GPIO 6 (D3)
#define RGB_LED_PIN             8       // D6-D5 -> GPIO 8 (D5)
#define RGB_LED_COUNT           4       // Mô-đun 4 LED RGB

// Nút nhấn đôi (Cổng Trắng D8-D7)
#define BUTTON_A_PIN            10      // D7 -> GPIO 10 (Chuyển chế độ AUTO / MANUAL)
#define BUTTON_B_PIN            17      // D8 -> GPIO 17 (Bật / Tắt quạt thủ công)
#define BUTTON_DEBOUNCE_MS      50

// ==========================================
// 3. NGƯỠNG VẬN HÀNH & CHU KỲ MẶC ĐỊNH
// ==========================================
#define TEMP_HIGH_THRESHOLD     30.0f   // Ngưỡng nhiệt độ bật quạt tự động (°C)
#define TEMP_HYSTERESIS         29.0f   // Ngưỡng trễ tắt quạt (°C)
#define LIGHT_LOW_THRESHOLD     30      // Ngưỡng ánh sáng yếu (%)
#define SENSOR_READ_INTERVAL_MS 2000    // Chu kỳ đọc cảm biến & gửi telemetry (2s)
#define LCD_ROTATE_INTERVAL_MS  3000    // Chu kỳ luân phiên 2 trang LCD (3s)
#define WIFI_RETRY_INTERVAL_MS  15000   // Chu kỳ kiểm tra/kết nối lại Wi-Fi non-blocking

// ==========================================
// 4. CẤU HÌNH BLE (T03)
// ==========================================
#define BLE_DEVICE_NAME         "YoloUNO_EnvNode"
#define BLE_SERVICE_UUID        "4fafc201-1fb5-459e-8fcc-c5c9c331914b"
#define BLE_CHARACTERISTIC_UUID "beb5483e-36e1-4688-b7f5-ea07361b26a8"

// ==========================================
// 5. CẤU HÌNH WI-FI NỘI BỘ (T07)
// ==========================================
#if defined(__has_include)
  #if __has_include("secrets.h")
    #include "secrets.h"
  #else
    #include "secrets.example.h"
  #endif
#else
  #include "secrets.example.h"
#endif

#ifndef WIFI_SSID
  #define WIFI_SSID             "YOUR_WIFI_2G_SSID"
#endif
#ifndef WIFI_PASSWORD
  #define WIFI_PASSWORD         "YOUR_WIFI_PASSWORD"
#endif

#endif // CONFIG_H