# Kiến trúc Tổng thể Hệ thống IoT Room Monitor (v2.0)

## 1. Mô hình Kiến trúc 3 Tầng & Đa phòng

Hệ thống tách biệt rõ tầng biên vật lý (Yolo UNO ESP32-S3 cho phòng chính), tầng Gateway thông minh đa phòng (hỗ trợ mở rộng không giới hạn phòng giả lập bằng Python, lưu trữ SQLite WAL và AI chuỗi thời gian) và tầng Cloud CoreIOT:

```text
+-----------------------------------------------------------------------------------+
|                        TẦNG CLOUD (CoreIOT / ThingsBoard)                         |
|  - Smart Room Environment Dashboard v2 (T11): 15 widgets, Switch Fan & Mode       |
|  - Root Rule Chain (T12): Auto On/Off hysteresis bằng JS + Alarm Create/Clear     |
|  - Device Profile Alarms & Notification (T13): Điều kiện xóa AND nghiêm ngặt      |
|  - Gateway Sync (T15): PC_Room_Gateway đồng bộ động YoloUNO_Room1 + SimRoom_*   |
+-----------------------------------------+-----------------------------------------+
                                          ^  |
         MQTT (connect, telemetry, attr)  |  |  MQTT (rpc, shared attributes)
         + SQLite offline_outbox FIFO     |  v
+-----------------------------------------------------------------------------------+
|                     TẦNG IOT GATEWAY CỤC BỘ (PC / Python 3)                       |
|  - Room Registry & DeviceBridge (T03, T08):                                       |
|      * Phòng chính (YoloUNO_Room1): Serial JSON + BLE Adv/GATT Failover           |
|      * Phòng thêm mới (SimRoom_2..N): Bộ mô phỏng nhiệt/ẩm/ánh sáng Python        |
|  - Per-Room Explainable AI (T09): Isolation Forest 6 đặc trưng chuỗi thời gian    |
|  - DatabaseManager (SQLite WAL): history, offline_outbox, event_logs, audit       |
|  - Local Web UI (T10, N06): Starlette + Unslopped HTML/CSS/JS, Thêm/Xóa phòng    |
+-----------------------------------------+-----------------------------------------+
                                          ^  |
                USB Serial JSON / BLE     |  |  Serial Command JSON + ACK
                (115200 bps + T03 RSSI)   |  |  (setFan / setMode / setThreshold)
                                          |  v
+-----------------------------------------------------------------------------------+
|            TẦNG THIẾT BỊ BIÊN PHÒNG CHÍNH (Yolo UNO ESP32-S3 / PlatformIO)        |
|  - SensorManager: DHT20 I2C (lọc trung vị 3 mẫu) + Light ADC 12-bit               |
|  - ActuatorDisplay: Quạt hysteresis (NVS), LCD 1602, 4 LED NeoPixel, 2 nút nhấn   |
|  - BLE Server (T03): YoloUNO_EnvNode (Scan Response 0xFFE0 + GATT Notify seq_id)  |
|  - Embedded Webserver (T07): HTTP cổng 80 (PROGMEM) hiển thị & điều khiển LAN     |
+-----------------------------------------------------------------------------------+
```

---

## 2. Cơ chế Đa phòng & Độ tin cậy

1. **Phân tách rõ Phòng thật & Phòng giả lập:** Phòng chính `YoloUNO_Room1` gắn cố định phần cứng ESP32-S3 (`is_primary=true`, không cho xóa), nhận dữ liệu thật qua Serial USB hoặc tự failover sang BLE `T03`. Các phòng thêm từ Web Local (`T10`) chạy `SimulatedRoomRunner` độc lập bằng Python và được `CoreIOTClient` đăng ký thành thiết bị con riêng trên CoreIOT (`T15`).
2. **Store-and-Forward chống mất dữ liệu:** Khi MQTT rớt mạng, mọi gói telemetry giữ nguyên dấu thời gian `ts` được ghi vào SQLite `offline_outbox` và đẩy bù FIFO ngay khi nối lại mạng.
3. **AI Chuỗi thời gian độc lập theo phòng (`T09`):** Mỗi phòng sở hữu một cửa sổ trượt `SlidingWindowFeatureBuffer` riêng để tính tốc độ tăng nhiệt (`temp_rise_rate`), tốc độ tăng ẩm (`hum_rise_rate`) và độ lệch trung bình động (`temp_dev_pos`), tránh nhiễu chéo giữa các phòng và phát hiện bất thường sớm trước khi chạm ngưỡng 30 °C.
4. **Ghi nhận sự kiện bền vững (`N06`):** Mọi sự cố AI, quá nhiệt, BLE failover, lỗi cảm biến DHT20, mất kết nối phần cứng/Cloud đều lưu SQLite `event_logs` kèm trạng thái xác nhận (Acknowledge) và xuất CSV.
