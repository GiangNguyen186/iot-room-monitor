# ĐẶC TẢ KIẾN TRÚC, SƠ ĐỒ ĐẤU NỐI & HỢP ĐỒNG DỮ LIỆU (DATA CONTRACT)

- **Tên đề tài:** Hệ thống giám sát và điều khiển môi trường phòng thông minh qua IoT Gateway
- **Thiết bị biên:** Yolo UNO (ESP32-S3)
- **IoT Gateway cục bộ:** PC chạy Python 3 (Serial + BLE + Isolation Forest + Streamlit)
- **Nền tảng Cloud:** CoreIOT (`app.coreiot.io`)
- **Phạm vi công nghệ:** `T03`, `T07`, `T08`, `T09`, `T10`, `T11`, `T12`, `T13`, `T15`

---

## 1. Kiến trúc hệ thống 3 tầng

```text
+-----------------------------------------------------------------------------------+
|                        TẦNG 3: ĐÁM MÂY (CLOUD - CoreIOT)                          |
|  - Thực thể Gateway: PC_Room_Gateway (Is Gateway = True) [T15]                    |
|  - Thiết bị con đồng bộ: YoloUNO_Room1 [T15]                                      |
|  - Dashboard giám sát & Switch điều khiển quạt từ xa [T11]                        |
|  - RuleChain tự động bật quạt (Temp > 30°C hoặc AI == Anomaly) [T12]              |
|  - Alarm & Notification Center cảnh báo vượt ngưỡng [T13]                         |
+-----------------------------------------------------------------------------------+
                                 ^                         |
         MQTT (v1/gateway/telemetry, connect)              | MQTT (v1/gateway/rpc)
                                 |                         v
+-----------------------------------------------------------------------------------+
|                     TẦNG 2: IoT GATEWAY CỤC BỘ (PC - Python)                      |
|  - Device Bridge: Đọc Serial JSON (chính) & quét gói tin BLE (T03) [T08]          |
|  - AI Engine: Mô hình Isolation Forest phân loại Normal / Anomaly [T09]           |
|  - Local UI: Dashboard Streamlit giám sát thời gian thực & điều khiển quạt [T10]  |
|  - CoreIOT Client: Đồng bộ dữ liệu lên Cloud & phân phối lệnh RPC xuống mạch [T08]|
+-----------------------------------------------------------------------------------+
                   ^                        ^                        |
      USB Serial (JSON, 115200)      BLE Advertising/Notify    USB Serial (CMD JSON)
                   |                        |                        v
+-----------------------------------------------------------------------------------+
|                   TẦNG 1: THIẾT BỊ BIÊN (EDGE - Yolo UNO ESP32-S3)                |
|  - Cảm biến: DHT20 (Nhiệt độ, Độ ẩm - I2C), Cảm biến ánh sáng (Analog)            |
|  - Hiển thị & Chấp hành: LCD 1602 (I2C), Quạt mini, 4 LED RGB, Nút nhấn đôi       |
|  - Giao tiếp nội bộ: Webserver LAN hiển thị & bật/tắt quạt qua HTTP [T07]         |
|  - Phát không dây: BLE Server/Advertising phát nhiệt độ & độ ẩm [T03]             |
+-----------------------------------------------------------------------------------+
