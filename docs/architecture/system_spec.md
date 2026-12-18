# ĐẶC TẢ KIẾN TRÚC, SƠ ĐỒ ĐẤU NỐI & HỢP ĐỒNG DỮ LIỆU (DATA CONTRACT v2.0)

- **Tên đề tài:** Hệ thống giám sát và điều khiển môi trường đa phòng thông minh qua IoT Gateway
- **Thiết bị biên (Phòng chính):** Yolo UNO (ESP32-S3) — chạy phần cứng thực tế
- **Các phòng mở rộng (Phòng 2..N):** Trình mô phỏng nhiệt - ẩm - ánh sáng bằng Python tích hợp trên Gateway, cho phép thêm/xóa trực tiếp từ Web Local
- **IoT Gateway cục bộ:** PC chạy Python 3 (Multi-Room Bridge: Serial + BLE + Python Simulators + Time-Series Explainable AI + SQLite + Web Local Starlette/Uvicorn)
- **Nền tảng Cloud:** CoreIOT (`app.coreiot.io`)
- **Phạm vi công nghệ:** `T03`, `T07`, `T08`, `T09`, `T10`, `T11`, `T12`, `T13`, `T15` + Nâng cao `N06`

---

## 1. Kiến trúc hệ thống 3 tầng & Đa phòng

```text
+-----------------------------------------------------------------------------------+
|                        TẦNG 3: ĐÁM MÂY (CLOUD - CoreIOT)                          |
|  - Thực thể Gateway: PC_Room_Gateway (Is Gateway = True) [T15]                    |
|  - Thiết bị con đồng bộ động theo phòng: YoloUNO_Room1, SimRoom_2, ... [T15]      |
|  - Dashboard giám sát, điều khiển Switch quạt & Mode [T11]                        |
|  - RuleChain tự động bật/tắt quạt & phân cấp cảnh báo [T12]                       |
|  - Alarm & Notification Center cảnh báo vượt ngưỡng & AI [T13]                   |
+-----------------------------------------------------------------------------------+
                          ^                                      |
   MQTT (v1/gateway/connect, telemetry, attributes)     MQTT (v1/gateway/rpc, attributes)
   + Store-and-Forward từ SQLite offline_outbox                  v
+-----------------------------------------------------------------------------------+
|                     TẦNG 2: IoT GATEWAY CỤC BỘ (PC - Python)                      |
|  - Room Registry (SQLite): Phòng chính (ESP32-S3) + Các phòng giả lập Python      |
|  - Device Bridge: Serial JSON + BLE Advertising/GATT Failover [T03, T08]          |
|  - AI Engine: Isolation Forest đa biến chuỗi thời gian + Explainable [T09]        |
|  - Persistent Storage (SQLite WAL): history, outbox, event_logs, command_audit    |
|  - Local Web UI (T10, N06): Starlette + Custom HTML/CSS/JS, Quản lý đa phòng      |
+-----------------------------------------------------------------------------------+
             ^                               ^                         |
  USB Serial (JSON, 115200)     BLE Adv / GATT Notify [T03]   USB Serial (CMD JSON)
             |                               |                         v
+-----------------------------------------------------------------------------------+
|            TẦNG 1: THIẾT BỊ BIÊN PHÒNG CHÍNH (EDGE - Yolo UNO ESP32-S3)           |
|  - Cảm biến: DHT20 (I2C, median filter), Cảm biến ánh sáng (ADC 12-bit)           |
|  - Chấp hành & Hiển thị: LCD 1602 (I2C), Quạt mini, 4 LED NeoPixel, 2 nút nhấn    |
|  - Giao tiếp nội bộ: HTTP Webserver LAN cổng 80 (PROGMEM) [T07]                   |
|  - Phát không dây: BLE Server (YoloUNO_EnvNode) với seq_id & Service Data [T03]   |
+-----------------------------------------------------------------------------------+
```

---

## 2. Sơ đồ phân chân phần cứng Yolo UNO (ESP32-S3)

| Thành phần ngoại vi | Chuẩn giao tiếp | Cổng Grove Yolo UNO | Chân GPIO / Địa chỉ | Vai trò |
| :--- | :--- | :--- | :--- | :--- |
| **DHT20** (Nhiệt độ & Độ ẩm) | I2C (dùng chung bus) | Đỏ (`I2C1`) | `SDA = GPIO 11`, `SCL = GPIO 12`, `0x38` | Đọc nhiệt độ (°C), độ ẩm (%), kiểm tra CRC/lỗi rút dây |
| **LCD 1602 RGB** | I2C (dùng chung bus) | Đỏ (`I2C2`) | `SDA = GPIO 11`, `SCL = GPIO 12`, `0x27` (hoặc `0x3F`) | Luân phiên 2 màn hình: thông số môi trường & trạng thái LAN/BLE |
| **Cảm biến ánh sáng** | Analog (ADC1) | Vàng (`A1-A0`) | `GPIO 1` (`A0`) | Đo cường độ sáng, lọc trung bình 8 mẫu chuẩn hóa `0–100%` |
| **Quạt mini (Relay/Driver)** | Digital Output | Trắng (`D4-D3`) | `GPIO 6` (`D3`) | Chấp hành làm mát (`HIGH = ON`, `LOW = OFF`), điều khiển hysteresis |
| **Mô-đun 4 LED RGB NeoPixel** | Single-wire WS2812 | Trắng (`D6-D5`) | `GPIO 8` (`D5`), `4 LED` | Chỉ thị màu: Xanh lá (Normal), Vàng (Ánh sáng yếu), Đỏ (Quá nhiệt/Lỗi), Xanh dương (Manual) |
| **Nút nhấn A (Mode)** | Digital Input (`INPUT_PULLUP`) | Trắng (`D8-D7`) | `GPIO 10` (`D7`) | Chuyển đổi `AUTO` ↔ `MANUAL` (chống dội phím 50ms) |
| **Nút nhấn B (Fan Toggle)** | Digital Input (`INPUT_PULLUP`) | Trắng (`D8-D7`) | `GPIO 17` (`D8`) | Bật/tắt quạt thủ công (tự động chuyển sang `MANUAL`) |
| **USB Type-C (CDC)** | UART over USB | Cổng USB-C | `115200 bps` | Xuất Telemetry JSON & nhận lệnh/ACK 2 chiều với Gateway |

---

## 3. Ngưỡng vận hành & Chính sách đa phòng

### 3.1. Ngưỡng mặc định
- **Ngưỡng bật quạt tự động (`TEMP_HIGH_THRESHOLD`):** `30.0 °C`
- **Ngưỡng trễ tắt quạt (`TEMP_HYSTERESIS`):** `29.0 °C` (chỉ tắt quạt ở chế độ `AUTO` khi nhiệt độ `<= 29.0 °C` và không có bất thường AI)
- **Ngưỡng ánh sáng yếu (`LIGHT_LOW_THRESHOLD`):** `30 %`
- **Chu kỳ lấy mẫu (`TELEMETRY_INTERVAL_SEC`):** `2.0 s`
- **Timeout failover BLE (`BLE_TIMEOUT_SEC`):** `8.0 s`
- **Timeout đánh dấu Edge Offline (`EDGE_OFFLINE_TIMEOUT_SEC`):** `10.0 s`

### 3.2. Phân loại phòng trên IoT Gateway
1. **Phòng chính (`YoloUNO_Room1`, `is_primary=true`, `backend_type="hardware"`):**
   - Gắn với thiết bị phần cứng thật **Yolo UNO (ESP32-S3)** qua kênh Serial USB (ưu tiên) và BLE (`YoloUNO_EnvNode`, failover tự động).
   - Không thể xóa khỏi danh sách phòng; được gắn nhãn rõ nguồn thực tế (`serial`, `ble`, `hardware_offline`, hoặc `mock_fallback` nếu bật chế độ dev trên PC).
2. **Các phòng mở rộng (`backend_type="simulator"`):**
   - Được tạo/xóa linh hoạt từ giao diện Web Local (`T10`).
   - Mô phỏng độc lập bằng Python trên Gateway theo mô hình vật lý (quán tính nhiệt, tác động làm mát của quạt, chu kỳ sáng, nhiễu Gaussian, các kịch bản lỗi/quá nhiệt phục vụ thử nghiệm).
   - Mỗi phòng được ánh xạ thành một thiết bị con riêng trên CoreIOT thông qua `PC_Room_Gateway` (`T15`).

---

## 4. Hợp đồng dữ liệu (Data Contract v2.0)

### 4.1. Edge -> Gateway qua Serial JSON (`115200 bps`, newline-delimited)

```json
{
  "device": "YoloUNO_Room1",
  "seq_id": 104,
  "edge_ts_ms": 208450,
  "temp": 28.6,
  "hum": 63.4,
  "light": 58,
  "fan_state": false,
  "mode": "AUTO",
  "sensor_ok": true,
  "ip": "192.168.1.42",
  "ble_active": true,
  "temp_threshold": 30.0,
  "temp_hysteresis": 29.0,
  "light_threshold": 30
}
```

### 4.2. Edge -> Gateway qua BLE (`T03`)

- **Device Name:** `YoloUNO_EnvNode`
- **Service UUID:** `4fafc201-1fb5-459e-8fcc-c5c9c331914b`
- **Characteristic UUID (`READ | NOTIFY`):** `beb5483e-36e1-4688-b7f5-ea07361b26a8`
- **Advertising Service Data (gọn <= 28 bytes cho scan thụ động):**
  `T:28.6,H:63.4,L:58,F:0,M:A,S:104`
- **GATT Characteristic Payload (JSON ngắn cho kết nối Notify):**
  `{"d":"YoloUNO_Room1","s":104,"t":28.6,"h":63.4,"l":58,"f":0,"m":"A","ok":1}`
- Gateway trích xuất thêm **`rssi_dbm`** từ BLE scanner và tính **`packet_loss_pct`** dựa trên độ hụt `seq_id`.

### 4.3. Gateway <-> Edge qua Serial Command & ACK JSON

Lệnh điều khiển từ Gateway xuống ESP32-S3:
```json
{"cmd_id": "cmd-8f2a", "method": "setFan", "params": true}
{"cmd_id": "cmd-8f2b", "method": "setMode", "params": "MANUAL"}
{"cmd_id": "cmd-8f2c", "method": "setThreshold", "params": {"temp_high": 31.0, "temp_hyst": 29.5, "light_low": 25}}
```

Phản hồi ACK tức thời từ ESP32-S3:
```json
{"type": "ack", "cmd_id": "cmd-8f2a", "method": "setFan", "status": "ok", "fan_state": true, "mode": "MANUAL", "temp_threshold": 31.0}
```

### 4.4. Gateway -> CoreIOT MQTT (`T08`, `T15`)

- **Kết nối / Ngắt kết nối thiết bị con:**
  - `v1/gateway/connect` -> `{"device": "<room_id>", "type": "SmartRoomNode"}`
  - `v1/gateway/disconnect` -> `{"device": "<room_id>"}`
- **Telemetry chuẩn (`v1/gateway/telemetry`):**
```json
{
  "<room_id>": [
    {
      "ts": 1733200000123,
      "values": {
        "temperature": 28.6,
        "humidity": 63.4,
        "light": 58,
        "heat_index": 29.8,
        "fan_state": false,
        "mode": "AUTO",
        "ai_status": "Normal",
        "ai_score": 0.142,
        "ai_reason": "Normal baseline",
        "source": "serial",
        "rssi": -58,
        "packet_loss": 0.0,
        "edge_online": true,
        "sensor_ok": true,
        "gateway_latency_ms": 4.2,
        "seq_id": 104,
        "room_type": "hardware"
      }
    }
  ]
}
```
- **Client & Shared Attributes (`v1/gateway/attributes`):** Đồng bộ `room_type`, `ip`, `temp_threshold`, `temp_hysteresis`, `light_threshold`, `mode`, `firmware_version`.
- **Two-Way RPC (`v1/gateway/rpc`):** Hỗ trợ `getFan`, `setFan`, `setMode`, `setThreshold`, trả phản hồi JSON kèm `id` khớp request để Widget Single Switch trên CoreIOT cập nhật chính xác trạng thái Boolean.

### 4.5. Cấu trúc lưu trữ bền vững SQLite (`gateway/data/gateway.db`)

| Bảng | Mục đích chính | Các cột khóa / trường trọng yếu |
| :--- | :--- | :--- |
| `rooms` | Danh sách đa phòng (Phòng chính ESP32-S3 + Các phòng Python Simulator) | `room_id (PK)`, `display_name`, `is_primary`, `backend_type`, `profile`, `temp_threshold`, `temp_hysteresis`, `light_threshold`, `sim_scenario`, `enabled` |
| `telemetry_history` | Lịch sử đo đạc dài hạn phục vụ biểu đồ, AI và đo lường | `room_id`, `seq_id`, `ts_epoch`, `temp`, `hum`, `light`, `heat_index`, `fan_state`, `mode`, `source`, `rssi_dbm`, `packet_loss_pct`, `ai_status`, `ai_score`, `ai_reason`, `gateway_latency_ms` |
| `offline_outbox` | Hàng đợi Store-and-Forward khi mất kết nối MQTT lên CoreIOT | `id (PK)`, `room_id`, `topic`, `payload_json`, `ts_ms`, `attempts`, `last_error` |
| `event_logs` | Trung tâm phát hiện & ghi nhận sự kiện (`N06`) | `id (PK)`, `room_id`, `ts_epoch`, `category`, `severity`, `message`, `details_json`, `acknowledged`, `acknowledged_at`, `ack_note` |
| `command_audit` | Nhật ký truy vết toàn bộ lệnh điều khiển & độ trễ ACK | `cmd_id`, `room_id`, `origin`, `method`, `params_json`, `status`, `latency_ms` |
| `ui_commands` | Hàng đợi lệnh an toàn giữa Web Local và Gateway Orchestrator | `id (PK)`, `room_id`, `method`, `params_json`, `origin`, `status` |
