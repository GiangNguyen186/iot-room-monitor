# Kiến trúc Tổng thể Hệ thống IoT Room Monitor

## 1. Mô hình Kiến trúc 3 Tầng (Edge – Gateway – Cloud)

Hệ thống được thiết kế theo mô hình phân tầng chuẩn IoT Công nghiệp & Dân dụng, tách biệt rõ trách nhiệm thu thập/chấp hành thời gian thực tại biên, xử lý thông minh tại Gateway cục bộ và trực quan hóa/tự động hóa trên nền tảng đám mây CoreIOT:

```text
+-----------------------------------------------------------------------------------+
|                        TẦNG CLOUD (CoreIOT / ThingsBoard)                         |
|  - Smart Room Environment Dashboard (T11): Value Cards, Time Series, RPC Switch   |
|  - Root Rule Chain (T12): Kiểm tra (temp > 30 || ai_status == 'Anomaly') -> RPC   |
|  - Alarm & Notification Center (T13): Sinh/xóa cảnh báo Critical & Chuông báo     |
+-----------------------------------------+-----------------------------------------+
                                          ^  |
                  MQTT Gateway API        |  |  MQTT Gateway RPC
                (v1/gateway/telemetry)    |  |  (v1/gateway/rpc)
                                          |  v
+-----------------------------------------------------------------------------------+
|                     TẦNG IOT GATEWAY CỤC BỘ (PC / Python 3)                       |
|  - CoreIOTClient (T08, T15): Đồng bộ thiết bị con YoloUNO_Room1 & RPC 2 chiều     |
|  - AnomalyDetector (T09): Mô hình Isolation Forest + lọc nhiễu 2 mẫu liên tiếp    |
|  - IoTGatewayOrchestrator (gateway/main.py): Điều phối đa luồng & ghi IPC atomic  |
|  - Streamlit Local Dashboard (T10): Giám sát thời gian thực & điều khiển tại chỗ  |
+-----------------------------------------+-----------------------------------------+
                                          ^  |
                    Serial UART JSON      |  |  Serial UART JSON Command
                   (115200 bps / Mock)    |  |  ({"cmd": "setFan", ...})
                                          |  v
+-----------------------------------------------------------------------------------+
|                   TẦNG THIẾT BỊ BIÊN (Yolo UNO ESP32-S3 / PlatformIO)             |
|  - Cảm biến & Chấp hành (T01, T02): DHT20, Cảm biến ánh sáng, Relay Quạt, LCD     |
|  - Giao tiếp không dây tầm gần (T03): BLE Node quảng bá dữ liệu môi trường phụ    |
|  - Webserver nội bộ LAN (T07): Giám sát & bật/tắt quạt trực tiếp qua IP nội bộ    |
+-----------------------------------------------------------------------------------+
```

---

## 2. Phân rã Luồng Dữ liệu Hai Chiều

### 2.1. Luồng Dữ liệu Chiều Lên (Uplink Telemetry & AI Inference)
1. **Thu thập tại biên (chu kỳ 2 giây):** Yolo UNO đọc nhiệt độ (`temp`), độ ẩm (`hum`), cường độ ánh sáng (`light`), trạng thái quạt (`fan_state`), chế độ (`AUTO`/`MANUAL`), trạng thái nút BLE (`ble_active`) và đóng gói thành chuỗi JSON gửi qua cổng Serial UART (`115200 bps`) lên PC Gateway.
2. **Suy luận AI tại Gateway (`T09`):** `AnomalyDetector` chuẩn hóa cặp giá trị `(temp, hum)` và đưa qua mô hình **Isolation Forest** đã huấn luyện sẵn. Để chống báo động giả do nhiễu cảm biến đơn điểm, trạng thái chỉ chuyển sang `Anomaly` khi có tối thiểu **2 mẫu liên tiếp** vượt ngưỡng bất thường (`consecutive_threshold=2`).
3. **Đồng bộ cục bộ & Đám mây:**
   - `IoTGatewayOrchestrator` ghi bản chụp trạng thái mới nhất ra `runtime_state.json` bằng cơ chế **Atomic Write** (tệp tạm gắn `PID` + `ThreadID` rồi `os.replace`) để giao diện Streamlit (`T10`) đọc liên tục mỗi 2 giây mà không gây tranh chấp cổng Serial.
   - `CoreIOTClient` đóng gói bản tin theo chuẩn **ThingsBoard MQTT Gateway API** (`v1/gateway/telemetry`) dưới danh nghĩa thiết bị con `YoloUNO_Room1` (`T15`).

### 2.2. Luồng Điều khiển & Tự động hóa Chiều Xuống (Downlink RPC)
1. **Kích hoạt lệnh:** Lệnh điều khiển có thể xuất phát từ 3 nguồn:
   - Người dùng gạt công tắc `Single Switch` trên CoreIOT Dashboard (`T11`).
   - CoreIOT `Root Rule Chain` tự động phát hiện `temperature > 30` hoặc `ai_status == 'Anomaly'` và kích hoạt node `RPC Call Request` gửi lệnh `setFan(true)` (`T12`).
   - Người dùng bấm nút điều khiển trực tiếp trên giao diện Streamlit cục bộ (`T10`).
2. **Thực thi & Phản hồi xác nhận:**
   - Gateway nhận bản tin tại topic `v1/gateway/rpc`, trích xuất `id` yêu cầu, chuyển tiếp lệnh xuống `DeviceBridge` (gửi JSON qua Serial hoặc cập nhật bộ giả lập), đồng thời gửi gói phản hồi kèm đúng `id` ngược lại `v1/gateway/rpc` trong vòng dưới `200ms` để đảm bảo giao diện Cloud không bị lỗi `Request timeout`.

---

## 3. Khả năng Chịu lỗi & Vận hành Linh hoạt
* **Chế độ Dual-Mode (Mock / Hardware):** Thông qua biến `USE_MOCK_DEVICE` trong `.env`, toàn bộ tầng Gateway, AI, Streamlit và CoreIOT Cloud vận hành đồng nhất cả khi chạy giả lập trên VS Code lẫn khi kết nối phần cứng thật tại phòng Lab.
* **Tự động kết nối lại (Auto-Reconnect):** `CoreIOTClient` tích hợp cơ chế `reconnect_delay_set` của `paho-mqtt`, tự động đăng ký lại topic `v1/gateway/rpc` và đồng bộ thiết bị con `v1/gateway/connect` ngay khi mạng Internet phục hồi.
