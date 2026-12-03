# Bảng Tổng hợp Minh chứng Kỹ thuật Hệ thống IoT Room Monitor

| Nhóm tầng | Mã / Hạng mục | Nội dung kỹ thuật triển khai | Tệp mã nguồn / Cấu hình | Tệp minh chứng (`docs/evidence/`) |
| :--- | :--- | :--- | :--- | :--- |
| **Tầng Biên (Edge)** | `T01` – `T02` | Đọc cảm biến DHT20, ánh sáng, hiển thị LCD 1602 & điều khiển Relay quạt (`AUTO`/`MANUAL`) | `firmware/src/main.cpp` | `T01_T02_edge_sensors_lcd.png` |
| **Tầng Biên (Edge)** | `T03` | Giao tiếp không dây tầm gần BLE giữa nút cảm biến phụ và Yolo UNO / Gateway | `firmware/src/`, `gateway/core/device_bridge.py` | `T03_ble_communication.png` |
| **Tầng Biên (Edge)** | `T04` – `T06` | Truyền thông Serial UART đóng gói JSON hai chiều giữa Yolo UNO và PC Gateway | `firmware/src/main.cpp`, `gateway/core/device_bridge.py` | `T04_T06_serial_protocol.png` |
| **Tầng Biên (Edge)** | `T07` | Webserver nhúng trực tiếp trên ESP32-S3 giám sát & điều khiển qua mạng LAN | `firmware/src/` | `T07_esp32_webserver.png` |
| **Tầng Gateway** | `T08`, `T15` | Kết nối MQTT Gateway API, tự động đăng ký thiết bị con (`v1/gateway/connect`) & xử lý RPC hai chiều | `gateway/core/coreiot_client.py`, `gateway/main.py` | `T08_gateway_flow.png` |
| **Tầng Gateway** | `T09` | Mô hình học máy Isolation Forest phát hiện bất thường nhiệt độ/độ ẩm thời gian thực | `gateway/ai/anomaly_detector.py` | `T09_ai_anomaly_detection.png` |
| **Tầng Gateway** | `T10` | Giao diện giám sát, biểu đồ thời gian thực, nhật ký sự kiện AI và bảng điều khiển cục bộ Streamlit | `gateway/ui/local_dashboard.py` | `T10_streamlit_dashboard.png` |
| **Tầng Cloud** | `T11` | Dashboard đám mây `Smart Room Environment Dashboard` (Value cards, Time series chart, Single Switch) | `docs/architecture/coreiot_dashboard.json` | `T11_coreiot_dashboard.png` |
| **Tầng Cloud** | `T12` | RuleChain tự động hóa: phát hiện `temperature > 30` hoặc `ai_status == 'Anomaly'` $\rightarrow$ gửi RPC `setFan(true)` | `docs/architecture/coreiot_rulechain.json` | `T12_rulechain_diagram.png` |
| **Tầng Cloud** | `T13` | Quy tắc sinh/xóa cảnh báo `Critical` trên Device Profile, Notification Center và bảng `Alarms table` | `docs/architecture/coreiot_dashboard.json` | `T13_alarm_notification.png` |
| **Tích hợp** | `E2E` | Kiểm thử tích hợp tự động toàn tuyến & vận hành trên VS Code / PlatformIO | `tests/test_e2e_integration.py`, `docs/VSCODE_LAB_GUIDE.md` | `LAB_hardware_demo.jpg` |
