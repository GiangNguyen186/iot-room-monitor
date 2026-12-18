import os

# Tự động nạp biến môi trường từ tệp .env nếu tồn tại
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_ENV_FILE = os.path.join(_PROJECT_ROOT, ".env")
if os.path.exists(_ENV_FILE):
    with open(_ENV_FILE, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, val = line.split("=", 1)
                os.environ.setdefault(key.strip(), val.strip())

# ==========================================
# 1. CHẾ ĐỘ VẬN HÀNH GATEWAY & ĐA PHÒNG
# ==========================================
# Phòng chính (YoloUNO_Room1) mặc định chạy trên phần cứng thật ESP32-S3.
# USE_MOCK_DEVICE=true cho phép fallback sang giả lập trên PC khi chưa cắm mạch thật.
USE_MOCK_DEVICE = os.getenv("USE_MOCK_DEVICE", "true").lower() == "true"
ALLOW_MAIN_MOCK_FALLBACK = os.getenv("ALLOW_MAIN_MOCK_FALLBACK", str(USE_MOCK_DEVICE)).lower() == "true"

# ==========================================
# 2. CẤU HÌNH GIAO TIẾP YOLO UNO (SERIAL & BLE)
# ==========================================
SERIAL_PORT = os.getenv("SERIAL_PORT", "/dev/ttyACM0")
SERIAL_BAUD_RATE = int(os.getenv("SERIAL_BAUD_RATE", "115200"))
TELEMETRY_INTERVAL_SEC = float(os.getenv("TELEMETRY_INTERVAL_SEC", "2.0"))

# Chế độ kênh truyền cho phòng chính: 'auto_failover' | 'serial_only' | 'ble_only'
GATEWAY_CHANNEL_MODE = os.getenv("GATEWAY_CHANNEL_MODE", "auto_failover")
ENABLE_BLE_SCANNER = os.getenv("ENABLE_BLE_SCANNER", "true").lower() == "true"
BLE_DEVICE_NAME = os.getenv("BLE_DEVICE_NAME", "YoloUNO_EnvNode")
BLE_SERVICE_UUID = "4fafc201-1fb5-459e-8fcc-c5c9c331914b"
BLE_CHARACTERISTIC_UUID = "beb5483e-36e1-4688-b7f5-ea07361b26a8"
BLE_TIMEOUT_SEC = float(os.getenv("BLE_TIMEOUT_SEC", "8.0"))
EDGE_OFFLINE_TIMEOUT_SEC = float(os.getenv("EDGE_OFFLINE_TIMEOUT_SEC", "10.0"))

# ==========================================
# 3. ĐỊNH DANH THIẾT BỊ & NGƯỠNG MẶC ĐỊNH
# ==========================================
GATEWAY_DEVICE_NAME = os.getenv("GATEWAY_DEVICE_NAME", "PC_Room_Gateway")
CHILD_DEVICE_NAME = os.getenv("CHILD_DEVICE_NAME", "YoloUNO_Room1")
PRIMARY_ROOM_DISPLAY_NAME = "Phòng chính · Yolo UNO ESP32-S3"

TEMP_HIGH_THRESHOLD = float(os.getenv("TEMP_HIGH_THRESHOLD", "30.0"))
TEMP_HYSTERESIS = float(os.getenv("TEMP_HYSTERESIS", "29.0"))
LIGHT_LOW_THRESHOLD = int(os.getenv("LIGHT_LOW_THRESHOLD", "30"))

# ==========================================
# 4. CẤU HÌNH COREIOT CLOUD & WEB LOCAL
# ==========================================
COREIOT_HOST = os.getenv("COREIOT_HOST", "app.coreiot.io")
COREIOT_PORT = int(os.getenv("COREIOT_PORT", "1883"))
COREIOT_GATEWAY_TOKEN = os.getenv("COREIOT_GATEWAY_TOKEN", "YOUR_GATEWAY_ACCESS_TOKEN")

WEB_HOST = os.getenv("GATEWAY_WEB_HOST", "127.0.0.1")
WEB_PORT = int(os.getenv("GATEWAY_WEB_PORT", "8501"))

# ==========================================
# 5. ĐƯỜNG DẪN DỮ LIỆU, SQLITE & MÔ HÌNH AI
# ==========================================
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.getenv("GATEWAY_DB_PATH", os.path.join(DATA_DIR, "gateway.db"))
AI_MODEL_PATH = os.path.join(BASE_DIR, "ai", "isolation_forest.joblib")
AI_DATASET_PATH = os.path.join(BASE_DIR, "ai", "room_env_data.csv")
SHARED_STATE_PATH = os.path.join(BASE_DIR, "config", "runtime_state.json")
UI_COMMANDS_PATH = os.path.join(BASE_DIR, "config", "ui_commands.json")
