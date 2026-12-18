# Hướng dẫn Vận hành trên Visual Studio Code & PlatformIO (Giả lập & Phần cứng Lab)

## 1. Chế độ Phát triển & Kiểm thử Đa phòng trên PC

1. Mở thư mục `iot-room-monitor` trong VS Code và kích hoạt `.venv`.
2. Đảm bảo tệp `.env` có `USE_MOCK_DEVICE=true` khi chưa cắm mạch thật.
3. Mở **Split Terminal** trong VS Code:
   - **Terminal trái (Gateway Orchestrator):**
     ```bash
     python -m gateway.main
     ```
   - **Terminal phải (Web Local Đa phòng — cổng `8501`):**
     ```bash
     python -m gateway.ui.local_dashboard
     ```
4. Mở `http://127.0.0.1:8501` trên trình duyệt:
   - Quan sát phòng chính `YoloUNO_Room1`.
   - Bấm **Thêm phòng giả lập** để tạo thêm các phòng Python (vd: `SimRoom_Server`, `SimRoom_Lab2`) và kích hoạt kịch bản **Tăng nhiệt nhanh** để kiểm thử AI & `N06`.

---

## 2. Chuyển sang Phần cứng Thật Yolo UNO (ESP32-S3) tại Phòng Lab

1. **Tạo cấu hình Wi-Fi nội bộ cho ESP32-S3:**
   ```bash
   cp firmware/include/secrets.example.h firmware/include/secrets.h
   ```
   Điền `WIFI_SSID` và `WIFI_PASSWORD` thực tế vào `firmware/include/secrets.h` *(tệp đã được `.gitignore` loại trừ)*.

2. **Biên dịch và nạp Firmware qua PlatformIO:**
   - Cắm cáp USB-C vào mạch Yolo UNO (ESP32-S3).
   - Chạy `pio run -e yolouno_esp32s3 -t upload` (hoặc nút Upload trên thanh công cụ PlatformIO).
   - Đóng Serial Monitor nếu đang mở để nhường cổng Serial cho Python Gateway.

3. **Kích hoạt chế độ phần cứng thật trong `.env`:**
   ```env
   USE_MOCK_DEVICE=false
   SERIAL_PORT=/dev/ttyACM0
   GATEWAY_CHANNEL_MODE=auto_failover
   ```
   *(Thay `/dev/ttyACM0` bằng `COMx` nếu dùng Windows).*

4. **Khởi chạy lại Gateway & Web Local:**
   - Phòng chính `YoloUNO_Room1` lúc này hiển thị nhãn **`ESP32-S3 · USB Serial`** (hoặc tự chuyển **`ESP32-S3 · BLE Failover`** kèm `RSSI` khi rút cáp USB mà vẫn cấp nguồn ngoài cho ESP32-S3).
   - Mở trình duyệt tới địa chỉ IP hiển thị trên màn hình LCD 1602 (cổng `80`) để kiểm thử Webserver nhúng trên mạch (`T07`).
   - Các phòng phụ đã thêm từ Web Local vẫn tiếp tục chạy mô phỏng bằng Python song song với mạch thật.

5. **Import cấu hình Cloud CoreIOT v2 (`docs/architecture/`):**
   - Import `coreiot_rulechain.json`, `coreiot_device_profile.json`, và `coreiot_dashboard.json` lên `app.coreiot.io` để đồng bộ trọn vẹn `T11`, `T12`, `T13`, `T15`.
