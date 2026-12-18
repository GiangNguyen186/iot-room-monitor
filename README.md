# IoT Room Monitor — Hệ thống Giám sát & Điều khiển Đa phòng Thông minh qua IoT Gateway

Hệ thống IoT 3 tầng hoàn chỉnh kết hợp **Yolo UNO (ESP32-S3)** chạy phần cứng thực tế tại **Phòng chính (`YoloUNO_Room1`)**, **các phòng mở rộng chạy mô phỏng vật lý bằng Python**, **PC IoT Gateway** (`SQLite WAL` + `Time-Series Explainable AI` + `Web Local thiết kế bằng skill unslop`), và nền tảng đám mây **CoreIOT (`app.coreiot.io`)**.

---

## Mục lục

1. [Tổng quan Kiến trúc & Phần cứng](#1-tổng-quan-kiến-trúc--phần-cứng)
2. [Tổng hợp Mã & Điểm Công nghệ (`ThongBao_BaiTapLon_IoT`)](#2-tổng-hợp-mã--điểm-công-nghệ-thongbao_baitaplon_iot)
3. [Cấu trúc Thư mục Dự án](#3-cấu-trúc-thư-mục-dự-án)
4. [Hướng dẫn Cài đặt & Khởi chạy Hệ thống](#4-hướng-dẫn-cài-đặt--khởi-chạy-hệ-thống)
5. [Hướng dẫn Chạy & Demo Chi tiết Từng Mã Công nghệ (`T03`–`T15`, `N06`)](#5-hướng-dẫn-chạy--demo-chi-tiết-từng-mã-công-nghệ)
6. [Kiểm thử Tự động, Huấn luyện AI & Đo đạc Chương 4](#6-kiểm-thử-tự-động-huấn-luyện-ai--đo-đạc-chương-4)
7. [Xử lý Sự cố Thường gặp](#7-xử-lý-sự-cố-thường-gặp)

---

## 1. Tổng quan Kiến trúc & Phần cứng

### 1.1. Kiến trúc 3 tầng & Đa phòng

```text
+-----------------------------------------------------------------------------------+
|                        TẦNG 3: CLOUD (CoreIOT — app.coreiot.io)                   |
|  - PC_Room_Gateway (Is Gateway = True) đồng bộ động nhiều phòng con [T15]         |
|  - Smart Room Environment Dashboard v2 (15 widgets, RPC Switch Fan & Mode) [T11]  |
|  - Root Rule Chain v2: Auto On/Off hysteresis JS + Alarm đa cấp [T12]             |
|  - SmartRoomNode Device Profile & Notification Center [T13]                       |
+-----------------------------------------+-----------------------------------------+
                                          ^  |
         MQTT (connect, telemetry, attr)  |  |  MQTT (rpc, shared attributes)
         + Store-and-Forward từ SQLite    |  v
+-----------------------------------------------------------------------------------+
|                     TẦNG 2: PC IoT GATEWAY (Python 3)                             |
|  - Room Registry (SQLite): Phòng chính ESP32-S3 + Các phòng Python Simulator      |
|  - DeviceBridge: Serial JSON + BLE Advertising/GATT Failover [T03, T08]           |
|  - AI Engine: Isolation Forest 6 đặc trưng chuỗi thời gian + Explainable [T09]    |
|  - SQLite WAL (6 bảng): history, offline_outbox, event_logs, command_audit        |
|  - Web Local (Starlette + Uvicorn, unslop): Đa phòng + Sự kiện N06 [T10, N06]     |
+-----------------------------------------+-----------------------------------------+
                                          ^  |
               USB Serial JSON / BLE      |  |  Serial Command JSON + ACK
              (115200 bps + T03 RSSI)     |  |  (setFan / setMode / setThreshold)
                                          |  v
+-----------------------------------------------------------------------------------+
|            TẦNG 1: THIẾT BỊ BIÊN PHÒNG CHÍNH (Yolo UNO ESP32-S3)                  |
|  - SensorManager: DHT20 I2C (lọc trung vị 3 mẫu) + Light ADC + Heat Index         |
|  - ActuatorDisplay: Quạt hysteresis (NVS), LCD 1602, 4 NeoPixel, 2 nút nhấn       |
|  - BLE Server (YoloUNO_EnvNode): Scan Response 0xFFE0 + GATT Notify seq_id [T03]  |
|  - HTTP Webserver cổng 80 nhúng PROGMEM điều khiển LAN độc lập [T07]              |
+-----------------------------------------------------------------------------------+
```

### 1.2. Sơ đồ phân chân phần cứng Yolo UNO (ESP32-S3)

| Thiết bị ngoại vi | Chuẩn / Cổng Grove | Chân GPIO / Địa chỉ | Chức năng |
| :--- | :--- | :--- | :--- |
| **DHT20** | I2C (`I2C1` đỏ) | `SDA = 11`, `SCL = 12`, `0x38` | Đo nhiệt độ, độ ẩm (lọc trung vị 3 mẫu) |
| **LCD 1602** | I2C (`I2C2` đỏ) | `SDA = 11`, `SCL = 12`, `0x27` / `0x3F` | Xoay vòng 2 trang: thông số & IP LAN / BLE |
| **Cảm biến ánh sáng** | Analog (`A1-A0` vàng) | `GPIO 1` (`A0`) | Đo ánh sáng trung bình 8 mẫu (`0–100%`) |
| **Quạt mini** | Digital (`D4-D3` trắng) | `GPIO 6` (`D3`) | Điều khiển làm mát hysteresis (`30.0°C / 29.0°C`) |
| **4 LED NeoPixel** | Digital (`D6-D5` trắng) | `GPIO 8` (`D5`), `4 LED` | Chỉ thị trạng thái: Xanh lá / Vàng / Đỏ / Xanh dương |
| **Nút nhấn A / B** | Digital (`D8-D7` trắng) | `GPIO 10` (`A`), `GPIO 17` (`B`) | Đổi `AUTO ↔ MANUAL` (`A`), Bật/Tắt quạt (`B`) |
| **USB Type-C (CDC)** | UART over USB | `115200 bps` | Telemetry JSON & nhận lệnh/ACK 2 chiều |

---

## 2. Tổng hợp Mã & Điểm Công nghệ (`ThongBao_BaiTapLon_IoT`)

### Bảng A — Các yếu tố công nghệ cốt lõi (tối đa `8.0 / 8.0` điểm)

| Mã | Yếu tố công nghệ | Điểm | Triển khai thực tế trong hệ thống |
| :--- | :--- | :---: | :--- |
| **`T03`** | Cảm biến sử dụng kết nối BLE với thiết bị khác | `1.5` | ESP32-S3 phát đồng thời Scan Response `0xFFE0` + GATT Notify có `seq_id`; Gateway thu `rssi_dbm`, tính `packet_loss_pct` và tự failover khi đứt Serial |
| **`T07`** | Webserver trên thiết bị (hiển thị, điều khiển local) | `1.0` | HTTP Server cổng `80` nhúng `PROGMEM` trên ESP32-S3, vận hành độc lập qua LAN với API `/api/status`, `/api/fan`, `/api/mode`, `/api/threshold` |
| **`T08`** | IoT Gateway trên PC tổng hợp, đẩy CoreIOT & phân phối lệnh | `1.0` | `IoTGatewayOrchestrator` + `DeviceBridge` + `DatabaseManager` đồng bộ đa phòng, Store-and-Forward SQLite, đo trễ ACK hai chiều |
| **`T09`** | Chức năng AI chạy trên IoT Gateway local | `1.0` | `Isolation Forest` 6 đặc trưng chuỗi thời gian (`temp`, `hum`, `light`, `temp_rise_rate`, `hum_rise_rate`, `temp_dev_pos`), chia Train/Val/Test độc lập theo episode, giải thích nguyên nhân |
| **`T10`** | Giao diện giám sát – điều khiển trên IoT Gateway local | `1.0` | Web Local (`Starlette` + `Uvicorn` cổng `8501`) dựng lại bằng skill `unslop`, thêm/xóa phòng giả lập Python, điều khiển & xem biểu đồ SVG ngưỡng |
| **`T11`** | Dashboard giám sát & điều khiển từ xa trên CoreIOT | `1.0` | `coreiot_dashboard.json` (15 widget): Value cards, Time-series chart, Fan Switch (`getFan`/`setFan`), Mode Switch (`setMode`), `ai_score`, `ai_reason`, BLE RSSI/loss, Alarms table |
| **`T12`** | RuleChain phát triển tính năng thông minh | `1.0` | `coreiot_rulechain.json`: sửa lỗi JS tạo RPC, tự bật quạt khi quá nhiệt/`AI Anomaly`, tự tắt quạt hysteresis (`<= 29.0°C && Normal && AUTO`), tạo/xóa Alarm |
| **`T13`** | Gửi cảnh báo Notification khi vượt ngưỡng | `0.5` | `coreiot_device_profile.json` + Alarm đa cấp (`CRITICAL`/`MAJOR`) dùng điều kiện xóa `AND` nghiêm ngặt & Notification Center Rules |
| **`T15`** | IoT Gateway trên CoreIOT đồng bộ với Gateway local | `2.0` | Đồng bộ động mọi phòng (`YoloUNO_Room1` + `SimRoom_*`) qua `v1/gateway/connect`, `v1/gateway/disconnect`, `v1/gateway/telemetry`, `v1/gateway/attributes`, `v1/gateway/rpc` |
| **Tổng Bảng A** | *(9 mã = `10.0` điểm thực hiện, quy đổi trần quy chế)* | **`8.0 / 8.0`** | Đạt trần tối đa yếu tố công nghệ |

### Bảng B — Tính năng nâng cao (điểm cộng, tối đa `1.0 / 1.0` điểm)

| Mã | Tính năng nâng cao | Điểm | Triển khai thực tế trong hệ thống |
| :--- | :--- | :---: | :--- |
| **`N06`** | Dashboard thiết kế riêng, phát hiện & ghi nhận sự kiện | `1.0` | Giao diện Web Local tự phát triển lưu SQLite `event_logs` (`AI_ANOMALY`, `OVER_TEMP`, `BLE_FAILOVER`, `SENSOR_FAULT`, `EDGE_OFFLINE`, `CLOUD_OFFLINE`), lọc đa chiều, Acknowledge & xuất CSV |

> **Tổng điểm kỹ thuật & nâng cao đăng ký:** **`8.0 (Bảng A) + 1.0 (N06) = 9.0 / 9.0`** *(chưa tính tối đa `2.0` điểm báo cáo)*.

---

## 3. Cấu trúc Thư mục Dự án

```text
iot-room-monitor/
├── firmware/                          # Firmware Yolo UNO ESP32-S3 (PlatformIO / C++)
│   ├── include/
│   │   ├── config.h                   # Phân chân Grove, ngưỡng mặc định, BLE UUID
│   │   ├── secrets.example.h          # Mẫu cấu hình Wi-Fi
│   │   └── secrets.h                  # Wi-Fi thực tế (đã gitignore)
│   ├── lib/
│   │   ├── SensorManager/             # DHT20 I2C (median 3 mẫu), Light ADC, Heat Index
│   │   ├── ActuatorDisplay/           # Quạt hysteresis, NVS Preferences, NeoPixel, LCD 1602, nút nhấn
│   │   └── LocalWebServer/            # HTTP Webserver cổng 80 PROGMEM (T07)
│   ├── platformio.ini                 # Môi trường esp32-s3-devkitc-1 (huge_app.csv, USB CDC)
│   └── src/main.cpp                   # Loop non-blocking, BLE Adv/GATT, Serial JSON + ACK
│
├── gateway/
│   ├── ai/
│   │   ├── features.py                # 6 đặc trưng chuỗi thời gian & Explainable AI
│   │   ├── data_collector.py          # Thu thập dữ liệu Serial thật / xuất episode SQLite
│   │   ├── train_model.py             # Train/Val/Test độc lập theo episode & so sánh Baseline (T09)
│   │   ├── anomaly_detector.py        # Bộ suy luận trượt cửa sổ tách riêng theo từng phòng
│   │   ├── room_env_data.csv          # Tập dữ liệu huấn luyện theo episode
│   │   └── isolation_forest.joblib    # Model bundle v2.0 + chỉ số kiểm thử độc lập
│   ├── config/settings.py             # Quản lý biến môi trường .env, ngưỡng & đường dẫn SQLite
│   ├── core/
│   │   ├── coreiot_client.py          # MQTT Gateway API, Store-and-Forward, Shared Attrs, RPC
│   │   ├── device_bridge.py           # Serial + BLE Scan/GATT Failover + Python Room Simulators
│   │   └── test_mqtt_connect.py       # Kiểm tra nhanh kết nối tới CoreIOT
│   ├── storage/db_manager.py          # SQLite WAL 6 bảng (rooms, history, outbox, events, audit, ui_cmd)
│   ├── ui/
│   │   ├── local_dashboard.py         # Server Starlette + Uvicorn cổng 8501 (T10, N06)
│   │   └── static/{index.html,styles.css,app.js}  # Giao diện đa phòng dựng bằng skill unslop
│   ├── main.py                        # IoTGatewayOrchestrator trung tâm
│   └── requirements.txt               # Thư viện Python phụ thuộc
│
├── tests/
│   ├── test_stage1_storage.py         # Unit test SQLite WAL, đa phòng & Store-and-Forward
│   ├── test_stage3_gateway.py         # Unit test BLE parser, failover & đa thiết bị RPC
│   ├── test_stage4_ai.py              # Unit test AI 6 đặc trưng, phát hiện sớm < 30°C
│   ├── test_stage5_web_ui.py          # Unit test Web Local API, thêm/xóa phòng & N06 ACK/CSV
│   ├── test_stage6_coreiot_assets.py  # Kiểm tra JSON RuleChain, Device Profile & Dashboard
│   ├── test_e2e_integration.py        # Kiểm thử tích hợp toàn tuyến E2E
│   └── benchmark_metrics.py           # Đo đạc lặp N lần (mean, min, max, p95) cho Chương 4
│
├── docs/
│   ├── architecture/
│   │   ├── SYSTEM_ARCHITECTURE.md     # Mô tả chi tiết kiến trúc 3 tầng v2.0
│   │   ├── system_spec.md             # Bảng chân Grove & Data Contract v2.0
│   │   ├── coreiot_dashboard.json     # Dashboard CoreIOT v2 (15 widget)
│   │   ├── coreiot_rulechain.json     # RuleChain JS tự bật/tắt & Alarm đa cấp
│   │   └── coreiot_device_profile.json # SmartRoomNode Profile (Alarm rules & Clear AND)
│   ├── evidence/                      # Ảnh minh chứng & kết quả đo T09 / Chương 4
│   ├── DEMO_DEFENSE_SCRIPT.md         # Kịch bản thuyết trình & hỏi đáp bảo vệ 7–8 phút
│   ├── EVIDENCE_CHECKLIST.md          # Danh sách ánh xạ mã công nghệ ↔ minh chứng
│   └── VSCODE_LAB_GUIDE.md            # Hướng dẫn chạy Mock & nạp mạch trên VS Code / PlatformIO
├── .env.example                       # Mẫu biến môi trường Gateway
└── README.md
```

---

## 4. Hướng dẫn Cài đặt & Khởi chạy Hệ thống

### Bước 1: Chuẩn bị môi trường Python & biến môi trường `.env`
```bash
git clone <URL_REPO_CUA_BAN>
cd iot-room-monitor

python3 -m venv .venv
source .venv/bin/activate
pip install -r gateway/requirements.txt

cp .env.example .env
```
Mở `.env` và cấu hình:
```env
USE_MOCK_DEVICE=true                  # true: test PC chưa cắm mạch | false: chạy Yolo UNO thật
SERIAL_PORT=/dev/ttyACM0              # Linux: /dev/ttyACM0 (Windows: COM3, COM4...)
GATEWAY_CHANNEL_MODE=auto_failover    # auto_failover | serial_only | ble_only
GATEWAY_WEB_HOST=127.0.0.1
GATEWAY_WEB_PORT=8501
COREIOT_HOST=app.coreiot.io
COREIOT_PORT=1883
COREIOT_GATEWAY_TOKEN=<TOKEN_CUA_PC_Room_Gateway>
```

### Bước 2: Nạp cấu hình Cloud lên CoreIOT (`app.coreiot.io`)
Thực hiện theo đúng thứ tự:
1. **Profiles → Device profiles → `+` → Import device profile**: tải lên `docs/architecture/coreiot_device_profile.json` (`SmartRoomNode`). Vào **Entities → Devices**, gán `YoloUNO_Room1` (và các phòng con `SimRoom_*` nếu có) sang profile `SmartRoomNode`.
2. **Rule chains → `+` → Import rule chain**: tải lên `docs/architecture/coreiot_rulechain.json`, sau đó bấm biểu tượng lá cờ **Make rule chain root** để đặt làm Rule Chain gốc.
3. **Dashboards → `+` → Import dashboard**: tải lên `docs/architecture/coreiot_dashboard.json` (`Smart Room Environment Dashboard`).
4. **Notification center → Rules → `+` Add rule**: Trigger `Alarm`, chọn template thông báo Web (`Room Overheat Alert Template` hoặc `New alarm notification`), Recipients `Tenant Administrators`, Severity `CRITICAL` & `MAJOR`, Notify on `Alarm created` + `Alarm severity changed`. *(Nếu có rule cũ trùng chức năng thì xóa bớt để tránh gửi đúp).*

### Bước 3: Biên dịch & nạp Firmware xuống Yolo UNO ESP32-S3 (khi chạy mạch thật)
```bash
# Điền tên Wi-Fi 2.4GHz và mật khẩu vào firmware/include/secrets.h
cp firmware/include/secrets.example.h firmware/include/secrets.h

cd firmware
pio run -e yolouno_esp32s3             # Chỉ kiểm tra biên dịch
pio run -e yolouno_esp32s3 -t upload   # Nạp xuống board Yolo UNO qua USB-C
```
*(Đóng Serial Monitor sau khi xem log khởi động để nhường cổng Serial cho Python Gateway).*

### Bước 4: Khởi chạy Gateway & Web Local (Split Terminal)
Mở 2 Terminal trong cùng thư mục `iot-room-monitor` (đã kích hoạt `.venv`):
- **Terminal 1 (IoT Gateway Orchestrator + Đồng bộ CoreIOT Cloud):**
  ```bash
  python -m gateway.main
  ```
- **Terminal 2 (Web Local Đa phòng — `http://127.0.0.1:8501`):**
  ```bash
  python -m gateway.ui.local_dashboard
  ```
*(Khi phát triển nhanh một người dùng có thể chỉ cần chạy Terminal 2; nếu Terminal 1 chưa bật, Web Local tự kích hoạt Orchestrator nội bộ trên cùng SQLite WAL mà không gây xung đột).*

---

## 5. Hướng dẫn Chạy & Demo Chi tiết Từng Mã Công nghệ

Sử dụng bảng tuần tự dưới đây khi quay **Video Demo (5–10 phút)** hoặc bảo vệ trực tiếp trước giảng viên:

### `T07` — Webserver nhúng trên thiết bị ESP32-S3 (1.0 điểm)
- **Cách demo:**
  1. Cấp nguồn và nạp firmware cho Yolo UNO ESP32-S3 (không cần bật `gateway.main`).
  2. Quan sát màn hình **LCD 1602** trang 2 lấy địa chỉ IP LAN (ví dụ `192.168.1.42`), mở trình duyệt truy cập `http://192.168.1.42/`.
  3. Bấm **Turn fan on / off**, **Switch to MANUAL / AUTO**, chỉnh ngưỡng bật/tắt quạt và bấm **Save NVS thresholds**.
- **Kết quả cần chỉ rõ:** Quạt vật lý, 4 LED NeoPixel và màn hình LCD trên Yolo UNO đổi trạng thái ngay lập tức qua HTTP cổng `80` (`GET /api/status`, `POST /api/fan`, `POST /api/threshold`) và vẫn giữ ngưỡng sau khi bấm nút Reset mạch.
- **Mã nguồn / Minh chứng:** `firmware/lib/LocalWebServer/`, `firmware/src/main.cpp` $\rightarrow$ `docs/evidence/T07_esp32_webserver.png`.

### `T03` — Cảm biến giao tiếp không dây BLE (`YoloUNO_EnvNode`) (1.5 điểm)
- **Cách demo:**
  1. Đặt `.env` với `USE_MOCK_DEVICE=false`, `GATEWAY_CHANNEL_MODE=auto_failover` và khởi chạy Terminal 1 (`python -m gateway.main`) + Terminal 2 (`Web Local`). Lúc này phòng chính `YoloUNO_Room1` nhận dữ liệu qua `serial` (`ESP32-S3 · USB Serial`).
  2. Cấp nguồn ngoài (sạc dự phòng/cổng USB khác) cho Yolo UNO rồi **rút cáp USB Serial khỏi PC** (hoặc đặt `GATEWAY_CHANNEL_MODE=ble_only` để kiểm thử nhanh).
- **Kết quả cần chỉ rõ:** Sau ~`3.8s` không thấy Serial, Gateway tự động failover sang đọc gói **BLE Advertising (`0xFFE0`) / GATT (`beb5483e-...`)**; trên Web Local và CoreIOT nhãn *Kênh truyền* chuyển sang `ble`, hiển thị rõ **BLE RSSI (dBm)**, **Packet loss (%)** dựa trên `seq_id`, đồng thời tab *Sự kiện (N06)* ghi nhận `BLE_FAILOVER`.
- **Mã nguồn / Minh chứng:** `firmware/src/main.cpp`, `gateway/core/device_bridge.py` (`parse_ble_payload`, `BleLinkTracker`, `_ble_scan_loop`) $\rightarrow$ `docs/evidence/T03_ble_communication.png`.

### `T08` — IoT Gateway cục bộ tổng hợp, phân phối lệnh & Store-and-Forward (1.0 điểm)
- **Cách demo:**
  1. Cho thấy luồng 2 chiều trên Terminal `gateway.main`: nhận Serial/BLE từ `YoloUNO_Room1` + dữ liệu từ các phòng Python, suy luận AI, lưu SQLite và đẩy lên CoreIOT; nhận lệnh điều khiển từ CoreIOT/Web Local phân phối đúng về phòng đích kèm **độ trễ ACK (`ms`)** trong bảng *Command Audit*.
  2. **Demo chịu lỗi mất mạng (Store-and-Forward):** Ngắt kết nối Wi-Fi/Internet của máy tính Gateway trong `15–20 giây`. Quan sát Web Local mục *Store-and-Forward* tăng dần số gói tin đang chờ trong `offline_outbox`; bật lại Internet để thấy toàn bộ bản tin được đẩy bù FIFO lên CoreIOT (`flush_outbox`), số chờ về `0 queued` và `0%` mất dữ liệu.
- **Mã nguồn / Minh chứng:** `gateway/main.py`, `gateway/core/coreiot_client.py`, `gateway/storage/db_manager.py` $\rightarrow$ `docs/evidence/T08_gateway_flow.png`.

### `T09` — AI chạy trên IoT Gateway local phát hiện bất thường chuỗi thời gian (1.0 điểm)
- **Cách demo:**
  1. Mở Web Local tại `http://127.0.0.1:8501`, chọn một phòng giả lập (hoặc phòng thật với máy sấy hơ ấm nhẹ DHT20).
  2. Với phòng giả lập, ở khung *Kịch bản kiểm thử phòng*, chọn **Tăng nhiệt nhanh (trước 30 °C)** $\rightarrow$ bấm **Kích hoạt**.
- **Kết quả cần chỉ rõ:** Ngay khi nhiệt độ tăng nhanh từ ~`26°C` lên `28.5°C` (**vẫn dưới ngưỡng tĩnh `30°C`**), mô hình **Isolation Forest 6 đặc trưng** chuyển trạng thái sang **`Anomaly`**, hiển thị `ai_score > 0.5` và lý do **`Early rapid heat climb (+... C)`**, đồng thời đánh dấu chấm đỏ trên biểu đồ SVG. Điều này chứng minh AI chuỗi thời gian ưu việt hơn hẳn lệnh `if temp > 30`.
- **Mã nguồn / Minh chứng:** `gateway/ai/{features.py,train_model.py,anomaly_detector.py}` $\rightarrow$ `docs/evidence/T09_ai_train_metrics.txt`, `T09_ai_anomaly_detection.png`.

### `T10` — Giao diện Giám sát – Điều khiển Web Local Đa phòng (`unslop`) (1.0 điểm)
- **Cách demo:**
  1. Truy cập `http://127.0.0.1:8501`: chỉ rõ **Phòng chính (`YoloUNO_Room1`)** gắn cố định với phần cứng ESP32-S3 (không có nút xóa và tự ẩn bộ kịch bản giả lập khi nhận `serial`/`ble` thật).
  2. Bấm **Thêm phòng giả lập** (nút `+`), tạo thêm 1–2 phòng mới (ví dụ `SimRoom_Server` hồ sơ *Phòng máy / Server*, `SimRoom_Lab2` hồ sơ *Phòng thí nghiệm*).
  3. Chuyển đổi qua lại giữa các phòng trên sidebar, thử nút **Bật quạt / Tắt quạt**, **Chế độ AUTO / MANUAL**, và vào tab **Ngưỡng & Truy vết lệnh** để đổi ngưỡng bật/tắt quạt (`30.0 / 29.0 °C`) cùng bảng *Command Audit*.
- **Kết quả cần chỉ rõ:** Giao diện tối giản chuẩn thiết bị đo (`Graphite` palette, lưới 4px, chữ số `tabular-nums`, biểu đồ SVG đa chuỗi kèm đường ngưỡng, không emoji/gradient dư thừa); mỗi phòng có luồng mô phỏng & biểu đồ độc lập, có thể xóa phòng giả lập nhưng phòng chính được bảo vệ.
- **Mã nguồn / Minh chứng:** `gateway/ui/local_dashboard.py`, `gateway/ui/static/{index.html,styles.css,app.js}` $\rightarrow$ `docs/evidence/T10_local_web_multiroom.png`.

### `N06` (Điểm cộng) — Dashboard thiết kế riêng phát hiện & ghi nhận sự kiện bền vững (1.0 điểm)
- **Cách demo:**
  1. Trong quá trình chạy demo (`T03`, `T09`, `T08` hoặc thêm/xóa phòng), mở tab **Sự kiện ghi nhận (N06)** trên Web Local.
  2. Thử **lọc** theo *Phòng*, *Mức độ* (`CRITICAL`, `MAJOR`, `WARNING`, `INFO`), và *Trạng thái*.
  3. Bấm **Xác nhận (Acknowledge)** một sự kiện hoặc **Xác nhận tất cả**, khởi động lại Gateway rồi mở lại web để chứng minh lịch sử vẫn còn nguyên trong SQLite; bấm **Xuất CSV** để tải báo cáo `.csv`.
- **Mã nguồn / Minh chứng:** `gateway/storage/db_manager.py` (`event_logs`), `gateway/ui/local_dashboard.py` (`/api/events/*`) $\rightarrow$ `docs/evidence/N06_event_center_sql.png`.

### `T15` — Đồng bộ Gateway CoreIOT với Gateway Local đa thiết bị (2.0 điểm)
- **Cách demo:**
  1. Đăng nhập `app.coreiot.io` $\rightarrow$ **Entities → Devices**.
  2. Mở Terminal `gateway.main` khi đã tạo thêm `SimRoom_Server` trên Web Local: chỉ rõ log `[T15] Synced child device connect: YoloUNO_Room1` và `[T15] Synced child device connect: SimRoom_Server`.
  3. Khi xóa phòng `SimRoom_Server` trên Web Local, Gateway gửi `v1/gateway/disconnect`; khi thiết bị chính mất tín hiệu quá `10s`, Gateway đồng bộ trạng thái offline lên Cloud.
- **Kết quả cần chỉ rõ:** Chỉ với **1 Access Token duy nhất** của `PC_Room_Gateway`, mọi phòng (cả phần cứng ESP32-S3 và phòng Python thêm động) đều tự động xuất hiện dưới dạng thiết bị con và đồng bộ telemetry + RPC + Shared Attributes 2 chiều.
- **Mã nguồn / Minh chứng:** `gateway/core/coreiot_client.py`, `gateway/main.py` $\rightarrow$ `docs/evidence/T15_child_device_telemetry.png`.

### `T11` — Dashboard Giám sát & Điều khiển từ xa trên CoreIOT (1.0 điểm)
- **Cách demo:**
  1. Mở **Smart Room Environment Dashboard** trên `app.coreiot.io`.
  2. Trình bày 15 widget: các thẻ giá trị (`temperature`, `humidity`, `light`, `ai_status`, `mode`, `ai_score`, `ai_reason`, `rssi`, `source`, `packet_loss`, `gateway_latency_ms`), biểu đồ chuỗi thời gian, bảng Alarms, công tắc quạt (`Single Switch` dùng RPC `getFan`/`setFan`) và công tắc chế độ (`MANUAL`/`AUTO` dùng RPC `setMode`).
  3. Gạt công tắc quạt trên CoreIOT và chỉ rõ Terminal Gateway nhận `[RPC RX]` + mạch thật / Web Local đổi trạng thái quạt tức thời.
- **Mã nguồn / Minh chứng:** `docs/architecture/coreiot_dashboard.json` $\rightarrow$ `docs/evidence/T11_coreiot_dashboard.png`.

### `T12` — RuleChain tự động hóa thông minh trên CoreIOT (1.0 điểm)
- **Cách demo:**
  1. Đặt thiết bị ở chế độ `AUTO` và quạt đang tắt (`fan_state = false`).
  2. Kích hoạt quá nhiệt `>= 30.0°C` (hơ DHT20 hoặc bật kịch bản *Quá nhiệt*): node JS `Check Auto Turn-On` $\rightarrow$ `Build RPC setFan(true)` tự gửi RPC bật quạt.
  3. Khi nhiệt độ giảm `<= 29.0°C` và `ai_status == 'Normal'`, nhánh `Check Auto Cool-Off (Hysteresis <= 29C)` $\rightarrow$ `Build RPC setFan(false)` tự động gửi RPC tắt quạt; đồng thời kích hoạt Alarm `CRITICAL` / `MAJOR` và chỉ xóa Alarm khi thỏa mãn điều kiện `AND` (`<= 29.0°C && Normal && sensor_ok`).
- **Mã nguồn / Minh chứng:** `docs/architecture/coreiot_rulechain.json` $\rightarrow$ `docs/evidence/T12_rulechain_diagram.png`.

### `T13` — Hệ thống Alarm & Notification Center trên CoreIOT (0.5 điểm)
- **Cách demo:**
  1. Khi có cảnh báo quá nhiệt hoặc `AI Anomaly` (bằng RuleChain hoặc Device Profile `SmartRoomNode`), chỉ vào bảng **Alarms** trên Dashboard (`Severity: CRITICAL / MAJOR`, trạng thái `Active Unacknowledged`).
  2. Bấm vào biểu tượng **chuông thông báo** ở góc trên bên phải CoreIOT để hiển thị thông báo đẩy thời gian thực từ *Notification Center Rule*; thử Acknowledge / Clear Alarm khi môi trường ổn định trở lại.
- **Mã nguồn / Minh chứng:** `docs/architecture/coreiot_device_profile.json`, `docs/architecture/coreiot_rulechain.json` $\rightarrow$ `docs/evidence/T13_alarm_notification.png`.

---

## 6. Kiểm thử Tự động, Huấn luyện AI & Đo đạc Chương 4

### 6.1. Chạy toàn bộ bộ kiểm thử (Unit & E2E Tests)
```bash
source .venv/bin/activate
python -m unittest discover -s tests -p "test_*.py" -v
```
Kết quả hiện tại: **`21/21` test case PASS (`OK`)** bao phủ SQLite WAL đa luồng, parser BLE + failover, Store-and-Forward outbox, AI phát hiện sớm `< 30°C`, Web Local API thêm/xóa phòng + N06, kiểm tra đồ thị RuleChain/Dashboard JSON và E2E đa phòng.

### 6.2. Thu thập dữ liệu thật & Huấn luyện lại AI (`T09`)
```bash
# 1. Thu thập dữ liệu thực từ cảm biến ESP32-S3 qua Serial (tùy chọn)
python -m gateway.ai.data_collector --duration 60 --label 1 --scenario lab_normal

# 2. Hoặc xuất dữ liệu đã tích lũy từ SQLite sang episode CSV
python -m gateway.ai.data_collector --export-sqlite

# 3. Huấn luyện & đánh giá độc lập (không đánh giá trên tập Train)
python -m gateway.ai.train_model
```
Kết quả đánh giá trên tập **Held-out Test độc lập (280 mẫu)** lưu tại [docs/evidence/T09_ai_train_metrics.txt](docs/evidence/T09_ai_train_metrics.txt):

| Mô hình | Precision | Recall | F1-score | ROC-AUC | False Positive Rate |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Isolation Forest (6-feat TS, `T09`)** | `1.0000` | `0.9394` | **`0.9688`** | `1.0000` | **`0.0000`** |
| One-Class SVM (6-feat TS) | `0.6111` | `1.0000` | `0.7586` | `0.9838` | `0.0850` |
| Static Threshold Baseline (`>= 30°C`) | `0.7021` | `1.0000` | `0.8250` | — | `0.0567` |

### 6.3. Chạy bộ đo đạc định lượng Chương 4 (`mean / min / max / p95`)
```bash
# Đo trên Gateway PC (lặp N=100 lần)
python -m tests.benchmark_metrics --trials 100

# Khi cắm mạch thật Yolo UNO ESP32-S3, đo thêm BLE RSSI & packet loss thực tế trong 20s:
python -m tests.benchmark_metrics --trials 100 --live-hardware-sec 20
```
Kết quả tự động xuất ra [docs/evidence/CHAPTER4_BENCHMARK_RESULTS.md](docs/evidence/CHAPTER4_BENCHMARK_RESULTS.md) (đo gần nhất: AI inference trung bình `7.693 ms`, Gateway ingest + AI + SQLite + MQTT trung bình `8.680 ms`, RPC dispatch->ACK `0.284 ms`, Store-and-Forward replay `100/100` gói trong `1.82 ms` với `0.0%` mất gói).

---

## 7. Xử lý Sự cố Thường gặp

| Hiện tượng | Nguyên nhân thường gặp | Cách xử lý |
| :--- | :--- | :--- |
| `PermissionError` hoặc bận cổng `/dev/ttyACM0` | Đang mở PlatformIO Serial Monitor hoặc thiếu quyền `dialout` | Đóng Serial Monitor trong VS Code; trên Linux chạy `sudo usermod -aG dialout $USER` rồi đăng nhập lại |
| ESP32-S3 không kết nối được Wi-Fi (`T07` hiện `Offline LAN`) | Wi-Fi đang là băng tần `5GHz` hoặc chưa điền `secrets.h` | Đổi sang Wi-Fi `2.4GHz` trong `firmware/include/secrets.h` và nạp lại mạch |
| Web Local không mở kịch bản giả lập ở phòng chính | Phòng chính đang nhận dữ liệu thật từ ESP32-S3 (`serial`/`ble`) | Đây là hành vi thiết kế bảo vệ phòng thật; hãy bấm **Thêm phòng giả lập** để tạo phòng Python kiểm thử kịch bản |
| CoreIOT Dashboard không hiện số liệu sau khi import | Tài khoản CoreIOT mới có UUID thiết bị `YoloUNO_Room1` khác | Mở **Edit mode** trên Dashboard CoreIOT và gán lại datasource sang đúng thiết bị `YoloUNO_Room1` (hoặc Entity Alias `SmartRoomNode`) |
| Chuông Notification trên CoreIOT báo 2 lần | Còn quy tắc thông báo cũ trùng điều kiện `Alarm` | Vào **Notification center → Rules** và xóa quy tắc cũ |
