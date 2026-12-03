# Hướng dẫn Vận hành trên Visual Studio Code & PlatformIO (Giả lập & Phần cứng Lab)

Tài liệu này mô tả quy trình làm việc thống nhất trên **Visual Studio Code** cho cả hai giai đoạn: phát triển/kiểm thử giả lập tại nhà và kết nối mạch **Yolo UNO (ESP32-S3)** thật tại phòng Lab.

---

## 1. Chế độ Giả lập Toàn tuyến trên VS Code (Không cần phần cứng)

1. Mở thư mục dự án `iot-room-monitor` trong **VS Code**.
2. Kiểm tra tệp `.env` ở thư mục gốc đặt `USE_MOCK_DEVICE=true`.
3. Chia đôi khung Terminal tích hợp trong VS Code (bấm biểu tượng **Split Terminal** `◫` ở góc trên bên phải khung Terminal):
   - **Khung Terminal trái:** Chạy bộ điều phối Gateway:
     ```bash
     python -m gateway.main
     ```
   - **Khung Terminal phải:** Chạy giao diện cục bộ Streamlit:
     ```bash
     streamlit run gateway/ui/local_dashboard.py
     ```
4. Mở trình duyệt tại `http://localhost:8501` và `https://app.coreiot.io` để kiểm thử đầy đủ điều khiển quạt, AI phát hiện bất thường, RuleChain và cảnh báo Alarm.

---

## 2. Chuyển sang Phần cứng Thật Yolo UNO trên VS Code + PlatformIO (Khi lên Lab)

1. **Nạp Firmware biên bằng PlatformIO trong VS Code:**
   - Cắm cáp USB-C từ board **Yolo UNO (ESP32-S3)** vào máy tính.
   - Mở thư mục `firmware/` trong VS Code, cập nhật `WIFI_SSID` và `WIFI_PASSWORD` trong tệp cấu hình firmware.
   - Nhìn xuống thanh trạng thái màu xanh dưới cùng của VS Code, bấm biểu tượng **phích cắm (Auto / Port Switcher)** của PlatformIO để xác nhận tên cổng kết nối (ví dụ: `/dev/ttyACM0` hoặc `COM3`).
   - Bấm biểu tượng **mũi tên sang phải (`→` Upload)** của PlatformIO để biên dịch và nạp firmware xuống Yolo UNO.
   - *(Lưu ý quan trọng)*: Nếu bạn có mở **PlatformIO Serial Monitor** (biểu tượng ổ cắm điện) để xem log khởi động của ESP32-S3, hãy bấm biểu tượng **thùng rác** đóng Serial Monitor trước khi chạy Python Gateway để tránh xung đột chiếm cổng Serial.

2. **Chuyển cấu hình Gateway sang đọc Serial thật:**
   - Mở tệp `.env` ngay trong trình soạn thảo VS Code và sửa 2 dòng:
     ```env
     USE_MOCK_DEVICE=false
     SERIAL_PORT=/dev/ttyACM0
     ```
     *(Thay `/dev/ttyACM0` bằng đúng tên cổng hiển thị trên thanh trạng thái PlatformIO của VS Code).*

3. **Khởi chạy lại 2 khung Terminal trong VS Code:**
   - **Khung trái:** `python -m gateway.main`
   - **Khung phải:** `streamlit run gateway/ui/local_dashboard.py`
   - Lúc này thẻ **Kênh dữ liệu** trên Streamlit sẽ chuyển từ `MOCK` sang `SERIAL`, nhận trực tiếp thông số cảm biến DHT20, ánh sáng, BLE Node (`T03`) và điều khiển Relay quạt vật lý.
