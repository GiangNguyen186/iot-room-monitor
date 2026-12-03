# Kịch bản Trình diễn (Demo) & Phản biện Bảo vệ Đồ án

**Thời lượng dự kiến:** 7 – 8 phút  
**Môi trường trình diễn:** Visual Studio Code (Split Terminal) + Trình duyệt mở song song Streamlit (`localhost:8501`) và CoreIOT (`app.coreiot.io`).

---

## Phần 1: Trình tự Demo Trực tiếp (4 Màn)

### Màn 1: Tổng quan Kiến trúc & Tầng Biên PlatformIO (1.5 phút)
* **Thao tác:** Mở sơ đồ trong `docs/architecture/SYSTEM_ARCHITECTURE.md` và cấu trúc dự án trong VS Code Explorer. Nếu có phần cứng Yolo UNO, chỉ rõ cảm biến DHT20, ánh sáng, LCD 1602, Relay quạt và BLE Node.
* **Thuyết minh:** Trình bày kiến trúc 3 tầng (Edge – Gateway – Cloud), nhấn mạnh vai trò của PC Gateway trong việc chạy mô hình AI cục bộ và làm cầu nối giao thức giữa Serial UART với CoreIOT MQTT Gateway API (`PC_Room_Gateway` quản lý thiết bị con `YoloUNO_Room1`).

### Màn 2: Giám sát Cục bộ & Điều khiển Hai Chiều Đa Tầng (2 phút)
* **Thao tác:**
  1. Khởi chạy `python -m gateway.main` ở Terminal trái và `streamlit run gateway/ui/local_dashboard.py` ở Terminal phải của VS Code.
  2. Đặt trình duyệt chia đôi màn hình: bên trái là **Streamlit Local Dashboard**, bên phải là **CoreIOT Cloud Dashboard**.
  3. Bấm **Bật Quạt** trên CoreIOT Dashboard $\rightarrow$ chỉ rõ log `[RPC RX]` và `[RPC TX]` trên Terminal VS Code cùng trạng thái quạt trên Streamlit chuyển sang `ĐANG BẬT 🟢`.
* **Thuyết minh:** Chứng minh luồng đồng bộ thời gian thực hai chiều giữa Cloud, Gateway và thiết bị biên với độ trễ dưới 1 giây.

### Màn 3: Suy luận AI Bất thường, Tự động hóa RuleChain & Cảnh báo (3 phút)
* **Thao tác:**
  1. Bấm **Tắt Quạt** trên Streamlit để đưa mạch về trạng thái quạt tắt (`MANUAL`).
  2. Bấm nút **🔥 Giả lập quá nhiệt** trên Streamlit (hoặc hơ ấm cảm biến DHT20 nếu dùng mạch thật).
  3. Chỉ rõ diễn biến đồng bộ trên 3 màn hình:
     - **Gateway & Streamlit:** Nhiệt độ tăng vượt `30°C`, sau 2 mẫu liên tiếp mô hình Isolation Forest chuyển sang **`🚨 CẢNH BÁO BẤT THƯỜNG (ANOMALY)`** và ghi vào bảng **Nhật ký sự kiện**.
     - **CoreIOT RuleChain (`T12`):** Tự động phát hiện điều kiện vượt ngưỡng/AI bất thường và gửi lệnh RPC `setFan(true)` xuống bật quạt làm mát.
     - **CoreIOT Alarm & Notification (`T13`):** Bảng **Alarms** xuất hiện cảnh báo `Critical` và chuông thông báo góc trên bên phải nhảy số báo động.
* **Thuyết minh:** Giải thích sự phối hợp giữa **Edge/Gateway AI** (phát hiện đa biến nhiệt độ + độ ẩm) và **Cloud RuleChain** (tự động phản ứng xử lý sự cố và gửi thông báo cho người quản trị).

### Màn 4: Kiểm thử Tự động & Tổng kết (1 phút)
* **Thao tác:** Chạy nhanh lệnh `python -m unittest discover -s tests -p "test_*.py" -v` trong VS Code Terminal cho thấy toàn bộ 4 test case E2E đạt `OK`.

---

## Phần 2: Câu hỏi Phản biện Thường gặp (Q&A)

1. **Câu hỏi 1: Tại sao không cho ESP32-S3 (Yolo UNO) gửi thẳng dữ liệu lên CoreIOT mà phải đi qua PC Gateway?**
   * *Trả lời:* PC Gateway đảm nhiệm 3 vai trò mà vi điều khiển hạn chế tài nguyên khó thực hiện tối ưu: (1) Chạy mô hình học máy **Isolation Forest** (`scikit-learn`) phân tích bất thường ngay tại mạng cục bộ kể cả khi rớt Internet; (2) Thu thập và hợp nhất dữ liệu từ nhiều giao thức biên khác nhau (Serial UART + BLE Node); (3) Quản lý tập trung nhiều thiết bị con qua chuẩn **ThingsBoard Gateway API** (`v1/gateway/*`) chỉ với một kết nối MQTT duy nhất.

2. **Câu hỏi 2: Làm thế nào mô hình AI tránh được tình trạng báo động giả khi cảm biến bị nhiễu tức thời 1 mẫu?**
   * *Trả lời:* Lớp `AnomalyDetector` áp dụng cơ chế cửa sổ xác nhận liên tiếp (`consecutive_threshold=2`). Một điểm dữ liệu nhiễu đơn lẻ sẽ làm tăng bộ đếm nội bộ nhưng chưa phát cờ `Anomaly`; chỉ khi từ 2 chu kỳ đo liên tiếp trở lên đều rơi vào vùng bất thường thì hệ thống mới kích hoạt cảnh báo và đẩy sự kiện.

3. **Câu hỏi 3: Khi chạy đồng thời tiến trình nền `gateway/main.py` và giao diện `Streamlit`, làm sao tránh xung đột đọc/ghi dữ liệu?**
   * *Trả lời:* Chỉ duy nhất tiến trình `gateway/main.py` nắm giữ kết nối cổng Serial và MQTT. Giao diện Streamlit giao tiếp gián tiếp thông qua các tệp JSON được ghi theo cơ chế **Atomic Write** (ghi ra tệp tạm gắn `PID` và `ThreadID` rồi gọi `os.replace` ở mức hệ điều hành), đảm bảo không bao giờ xảy ra lỗi đọc nửa chừng hoặc tranh chấp phần cứng.
