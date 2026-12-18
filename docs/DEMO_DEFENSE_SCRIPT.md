# Kịch bản Trình diễn (Demo) & Phản biện Bảo vệ Đồ án

**Thời lượng dự kiến:** 7 – 8 phút  
**Môi trường trình diễn:** VS Code (Split Terminal) + Trình duyệt mở song song **Local Gateway Web (`http://127.0.0.1:8501`)**, **ESP32-S3 Edge Web (`http://<ESP_IP>/`)**, và **CoreIOT Cloud (`https://app.coreiot.io`)**.

---

## Phần 1: Trình tự Demo Trực tiếp (4 Màn)

### Màn 1: Phần cứng Biên ESP32-S3 & Webserver Nhúng LAN (`T03`, `T07`) — 2 phút
1. Chỉ rõ đấu nối Grove trên mạch Yolo UNO (DHT20 I2C, Light ADC, LCD 1602 luân phiên 2 trang, quạt GPIO 6, 4 LED NeoPixel, nút nhấn A/B).
2. Mở trình duyệt tới IP hiển thị trên LCD (`T07`): bật/tắt quạt qua LAN và lưu ngưỡng vào Flash NVS, chứng minh mạch chạy độc lập ngay cả khi tắt PC Gateway.

### Màn 2: Web Local Đa phòng (`unslop`) — Phòng chính Thật + Phòng Python Giả lập (`T10`, `T15`) — 2 phút
1. Mở `http://127.0.0.1:8501`:
   - Phòng chính **`YoloUNO_Room1`** đang nhận telemetry trực tiếp từ phần cứng ESP32-S3 (`serial`), hiển thị đầy đủ BLE RSSI & Packet Loss.
   - Bấm **Thêm phòng giả lập**, tạo nhanh `SimRoom_2` (hồ sơ *Phòng máy Server*) chạy bằng Python.
2. Quan sát trên CoreIOT Cloud (`T15`): thiết bị con `SimRoom_2` tự động xuất hiện và nhận telemetry song song với `YoloUNO_Room1` thông qua Gateway `PC_Room_Gateway`.

### Màn 3: AI Phát hiện Sớm Trước Ngưỡng, BLE Failover, Store-and-Forward & RuleChain (`T03`, `T08`, `T09`, `T12`, `T13`, `N06`) — 2.5 phút
1. **AI chuỗi thời gian (`T09`) & Sự kiện (`N06`):** Trên `SimRoom_2`, chọn kịch bản **Tăng nhiệt nhanh (trước 30 °C)**. Chỉ ra AI chuyển sang `Anomaly` kèm lý do `Early rapid heat climb (+... °C)` trước khi chạm 30 °C; mở tab **Sự kiện ghi nhận (N06)**, bấm **Xác nhận** và **Xuất CSV**.
2. **BLE Failover (`T03`) & Store-and-Forward (`T08`):** Rút cáp USB khỏi ESP32-S3 (giữ nguồn) để hệ thống chuyển kênh sang `BLE`, và ngắt mạng tạm thời để xem hàng đợi `offline_outbox` tích lũy rồi tự đẩy bù 0% mất gói khi nối lại mạng.
3. **RuleChain & Alarm (`T11`, `T12`, `T13`):** Trên CoreIOT, cho thấy RuleChain tự bật quạt khi quá nhiệt / AI bất thường và tự tắt khi nguội `<= 29 °C && AI Normal` ở chế độ `AUTO`, đồng thời sinh Alarm `CRITICAL`/`MAJOR`.

### Màn 4: Kiểm thử Tự động & Đo đạc Định lượng Chương 4 — 1 phút
1. Chạy `python -m unittest discover -s tests -p "test_*.py" -v`.
2. Chạy `python -m tests.benchmark_metrics --trials 100` để show bảng số liệu `mean / min / max / p95` phục vụ Chương 4 báo cáo.

---

## Phần 2: Câu hỏi Phản biện Trọng tâm (Q&A)

1. **AI trên Gateway (`T09`) có ưu điểm gì hơn một câu lệnh `if (temp > 30)`?**
   * *Trả lời:* Mô hình `Isolation Forest` sử dụng **6 đặc trưng chuỗi thời gian** (`temp`, `hum`, `light`, `temp_rise_rate`, `hum_rise_rate`, `temp_dev_pos`), được huấn luyện trên các episode chuẩn hóa và đánh giá trên tập Test độc lập. Kết quả thực nghiệm cho thấy AI phát hiện sớm các đợt gia tăng nhiệt đột ngột (`Early rapid heat climb`) khi nhiệt độ mới ở mức `27–29°C` và đạt `F1` cao hơn, tỉ lệ báo động giả (`FPR`) thấp hơn ngưỡng tĩnh.
2. **Phòng chính ESP32-S3 và các phòng Python giả lập phối hợp như thế nào trên cùng Gateway?**
   * *Trả lời:* `DeviceBridge` quản lý phòng chính qua luồng Serial UART + BLE `BleakScanner/GATT` (`source=serial|ble`), đồng thời sinh các luồng `SimulatedRoomRunner` độc lập cho những phòng thêm từ Web Local. Mọi phòng đi chung qua `AnomalyDetector` tách cửa sổ riêng, lưu chung vào SQLite WAL và ánh xạ thành các thiết bị con độc lập qua `v1/gateway/*` (`T15`).
3. **Cơ chế chống mất dữ liệu khi rớt mạng & chống race condition giữa Gateway và Web Local là gì?**
   * *Trả lời:* Gateway sử dụng **SQLite chế độ WAL (`Write-Ahead Logging`)** làm điểm lưu trữ dùng chung an toàn đa luồng/đa tiến trình. Lệnh từ Web Local đi qua bảng `ui_commands` và được truy vết độ trễ ACK trong `command_audit`; dữ liệu gửi CoreIOT thất bại được xếp vào `offline_outbox` FIFO và tự đồng bộ bù khi có mạng trở lại.
