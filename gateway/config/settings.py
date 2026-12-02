import os

# ==========================================
# 1. CHẾ ĐỘ VẬN HÀNH GATEWAY
# ==========================================
# True: Giả lập mạch Yolo UNO trên PC (dùng khi làm ở nhà)
# False: Kết nối mạch Yolo UNO thật qua USB Serial & BLE (dùng tại Lab)
USE_MOCK_DEVICE = os.getenv("USE_MOCK_DEVICE", "true").lower() == "true"

# ==========================================
# 2. CẤU HÌNH GIAO TIẾP YOLO UNO (SERIAL & BLE)
# ==========================================
# Trên Fedora/Linux thường là /dev/ttyACM0 hoặc /dev/ttyUSB0; trên Windows là COMx
SERIAL_PORT = os.getenv("SERIAL_PORT", "/dev/ttyACM0")
SERIAL_BAUD_RATE = 115200
TELEMETRY_INTERVAL_SEC = 2.0

# Cấu hình BLE (T03 - khớp với config.h trên firmware)
ENABLE_BLE_SCANNER = True
BLE_DEVICE_NAME = "YoloUNO_EnvNode"
BLE_SERVICE_UUID = "4fafc201-1fb5-459e-8fcc-c5c9c331914b"
BLE_CHARACTERISTIC_UUID = "beb5483e-36e1-4688-b7f5-ea07361b26a8"

# ==========================================
# 3. ĐỊNH DANH THIẾT BỊ & NGƯỠNG MẶC ĐỊNH
# ==========================================
GATEWAY_DEVICE_NAME = "PC_Room_Gateway"
CHILD_DEVICE_NAME = "YoloUNO_Room1"

TEMP_HIGH_THRESHOLD = 30.0
TEMP_HYSTERESIS = 29.0
LIGHT_LOW_THRESHOLD = 30

# ==========================================
# 4. CẤU HÌNH COREIOT CLOUD (Cập nhật ở Buổi 5)
# ==========================================
COREIOT_HOST = os.getenv("COREIOT_HOST", "app.coreiot.io")
COREIOT_PORT = int(os.getenv("COREIOT_PORT", "1883"))
COREIOT_GATEWAY_TOKEN = os.getenv("COREIOT_GATEWAY_TOKEN", "YOUR_GATEWAY_ACCESS_TOKEN")

# ==========================================
# 5. ĐƯỜNG DẪN DỮ LIỆU & MÔ HÌNH AI
# ==========================================
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AI_MODEL_PATH = os.path.join(BASE_DIR, "ai", "isolation_forest.joblib")
AI_DATASET_PATH = os.path.join(BASE_DIR, "ai", "room_env_data.csv")
SHARED_STATE_PATH = os.path.join(BASE_DIR, "config", "runtime_state.json")