# IoT Room Monitor — Hệ thống Giám sát & Điều khiển Môi trường Phòng Thông minh

Hệ thống IoT hoàn chỉnh kết hợp **Yolo UNO (ESP32-S3)** tại tầng biên, **Python IoT Gateway + AI Isolation Forest** trên máy tính cục bộ và nền tảng đám mây **CoreIOT**.

---

## 1. Cấu trúc Thư mục Dự án

```text
iot-room-monitor/
├── firmware/                     # Mã nguồn nhúng ESP32-S3 (PlatformIO / C++)
├── gateway/
│   ├── ai/
│   │   ├── anomaly_detector.py   # Mô hình Isolation Forest phát hiện bất thường (T09)
│   │   └── train_model.py        # Script huấn luyện & xuất mô hình AI
│   ├── config/
│   │   └── settings.py           # Quản lý cấu hình tập trung từ .env
│   ├── core/
│   │   ├── coreiot_client.py     # Khách hàng MQTT Gateway API & RPC 2 chiều (T08, T15)
│   │   └── device_bridge.py      # Giao tiếp Serial UART / BLE / Mock Yolo UNO (T03-T06)
│   ├── ui/
│   │   └── local_dashboard.py    # Giao diện giám sát & điều khiển cục bộ Streamlit (T10)
│   └── main.py                   # Bộ điều phối trung tâm tầng Gateway
├── tests/
│   └── test_e2e_integration.py   # Bộ kiểm thử tích hợp tự động toàn tuyến
├── docs/
│   ├── architecture/
│   │   ├── SYSTEM_ARCHITECTURE.md
│   │   ├── coreiot_dashboard.json
│   │   └── coreiot_rulechain.json
│   ├── evidence/                 # Ảnh chụp minh chứng các hạng mục kỹ thuật
│   ├── DEMO_DEFENSE_SCRIPT.md    # Kịch bản trình bày & hỏi đáp bảo vệ đồ án
│   ├── EVIDENCE_CHECKLIST.md     # Bảng đối chiếu minh chứng kỹ thuật
│   └── VSCODE_LAB_GUIDE.md       # Hướng dẫn vận hành trên VS Code & PlatformIO
├── .env.example                  # Mẫu cấu hình biến môi trường
└── requirements.txt              # Danh sách thư viện Python phụ thuộc
```

---

## 2. Hướng dẫn Cài đặt & Chạy trên Visual Studio Code

### Bước 1: Chuẩn bị môi trường Python trong VS Code
1. Mở thư mục `iot-room-monitor` bằng **Visual Studio Code**.
2. Mở Terminal tích hợp (`Ctrl + ` `) và khởi tạo môi trường ảo:
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. Sao chép tệp cấu hình mẫu và điền **Access Token** của `PC_Room_Gateway` trên CoreIOT:
   ```bash
   cp .env.example .env
   ```

### Bước 2: Chạy hệ thống ở Chế độ Giả lập (Không cần phần cứng)
1. Đảm bảo trong tệp `.env` đặt `USE_MOCK_DEVICE=true`.
2. Chia đôi Terminal trong VS Code (**Split Terminal** `◫`):
   - **Terminal trái (Gateway Orchestrator + Cloud Sync):**
     ```bash
     python -m gateway.main
     ```
   - **Terminal phải (Local Streamlit Dashboard):**
     ```bash
     streamlit run gateway/ui/local_dashboard.py
     ```
3. Truy cập giao diện cục bộ tại `http://localhost:8501` và giao diện Cloud tại `[https://app.coreiot.io](https://app.coreiot.io)`.

### Bước 3: Chạy Kiểm thử Tích hợp Tự động
```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

### Bước 4: Chuyển sang Phần cứng Thật Yolo UNO tại Phòng Lab
Xem hướng dẫn chi tiết tại [`docs/VSCODE_LAB_GUIDE.md`](docs/VSCODE_LAB_GUIDE.md): nạp firmware bằng **PlatformIO** trong VS Code, sau đó đổi `USE_MOCK_DEVICE=false` và `SERIAL_PORT=/dev/ttyACM0` trong tệp `.env`.
