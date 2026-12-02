import asyncio
import json
import logging
import random
import threading
import time
from typing import Any, Callable, Dict, Optional

import serial
from bleak import BleakScanner

from gateway.config import settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [DeviceBridge] %(message)s",
)
logger = logging.getLogger(__name__)


def parse_ble_payload(raw_text: str) -> Optional[Dict[str, float]]:
    """Giải mã gói tin BLE chuẩn Data Contract: 'T:28.5,H:62.0'."""
    try:
        parts = raw_text.strip().split(",")
        data = {}
        for part in parts:
            key, val = part.split(":")
            if key.strip() == "T":
                data["temp"] = float(val)
            elif key.strip() == "H":
                data["hum"] = float(val)
        if "temp" in data and "hum" in data:
            return data
    except Exception:
        return None
    return None


class DeviceBridge:
    """
    Cầu nối giao tiếp hai chiều giữa PC Gateway và Yolo UNO (T03, T08).
    Hỗ trợ chuyển đổi liền mạch giữa chế độ giả lập (Mock) và phần cứng thật (Serial + BLE).
    """

    def __init__(
        self,
        use_mock: bool = settings.USE_MOCK_DEVICE,
        port: str = settings.SERIAL_PORT,
        baudrate: int = settings.SERIAL_BAUD_RATE,
        on_telemetry: Optional[Callable[[Dict[str, Any]], None]] = None,
    ):
        self.use_mock = use_mock
        self.port = port
        self.baudrate = baudrate
        self.on_telemetry = on_telemetry

        self._lock = threading.Lock()
        self._running = False
        self._serial_conn: Optional[serial.Serial] = None

        # Trạng thái nội bộ dùng cho chế độ giả lập (Mock)
        self._mock_temp = 28.2
        self._mock_hum = 61.5
        self._mock_light = 72
        self._mock_fan = False
        self._mock_mode = "AUTO"
        self._mock_spike_ticks = 0

        # Trạng thái BLE (T03)
        self._ble_active = False
        self._ble_last_seen = 0.0
        self._ble_telemetry: Optional[Dict[str, float]] = None

        # Bản ghi telemetry chuẩn hóa mới nhất
        self._latest_telemetry: Optional[Dict[str, Any]] = None

    def start(self) -> None:
        """Khởi chạy các luồng đọc dữ liệu nền."""
        if self._running:
            return
        self._running = True

        if self.use_mock:
            logger.info("Khởi động ở CHẾ ĐỘ GIẢ LẬP (Mock Yolo UNO)...")
            t_worker = threading.Thread(target=self._mock_loop, daemon=True)
            t_worker.start()
        else:
            logger.info(f"Khởi động ở CHẾ ĐỘ PHẦN CỨNG THẬT ({self.port} @ {self.baudrate})...")
            t_serial = threading.Thread(target=self._serial_loop, daemon=True)
            t_serial.start()

            if settings.ENABLE_BLE_SCANNER:
                t_ble = threading.Thread(target=self._ble_thread_entry, daemon=True)
                t_ble.start()

    def stop(self) -> None:
        """Dừng các luồng giao tiếp và đóng cổng Serial."""
        self._running = False
        if self._serial_conn and self._serial_conn.is_open:
            try:
                self._serial_conn.close()
            except Exception:
                pass
        logger.info("Đã dừng DeviceBridge.")

    def get_latest_telemetry(self) -> Optional[Dict[str, Any]]:
        """Trả về bản sao dữ liệu telemetry mới nhất (an toàn đa luồng)."""
        with self._lock:
            return dict(self._latest_telemetry) if self._latest_telemetry else None

    def send_command(self, cmd_dict: Dict[str, Any]) -> bool:
        """
        Gửi lệnh điều khiển xuống Yolo UNO theo Data Contract:
        - {"cmd": "setFan", "value": true/false}
        - {"cmd": "setMode", "value": "AUTO"/"MANUAL"}
        """
        cmd = cmd_dict.get("cmd")
        value = cmd_dict.get("value")

        if cmd not in ("setFan", "setMode"):
            logger.warning(f"Lệnh không hợp lệ bị từ chối: {cmd_dict}")
            return False

        if self.use_mock:
            with self._lock:
                if cmd == "setFan":
                    self._mock_fan = bool(value)
                    self._mock_mode = "MANUAL"
                elif cmd == "setMode" and value in ("AUTO", "MANUAL"):
                    self._mock_mode = value
                logger.info(f"[MOCK CMD] Đã thực thi {cmd_dict} -> fan={self._mock_fan}, mode={self._mock_mode}")
            return True

        # Gửi xuống mạch Yolo UNO thật qua Serial
        payload = json.dumps(cmd_dict) + "\n"
        with self._lock:
            if not self._serial_conn or not self._serial_conn.is_open:
                logger.error("Không thể gửi lệnh: Cổng Serial chưa kết nối.")
                return False
            try:
                self._serial_conn.write(payload.encode("utf-8"))
                self._serial_conn.flush()
                logger.info(f"[SERIAL TX] Đã gửi: {payload.strip()}")
                return True
            except Exception as exc:
                logger.error(f"Lỗi khi gửi lệnh Serial: {exc}")
                return False

    def trigger_mock_anomaly(self, ticks: int = 5) -> None:
        """Hàm tiện ích dùng khi test ở nhà: giả lập nhiệt độ tăng vọt vượt ngưỡng 30°C."""
        with self._lock:
            self._mock_spike_ticks = ticks
            logger.info(f"[MOCK] Kích hoạt giả lập tăng nhiệt bất thường trong {ticks} chu kỳ.")

    def _normalize_payload(self, raw: Dict[str, Any], source: str) -> Optional[Dict[str, Any]]:
        """Chuẩn hóa dữ liệu nhận được về đúng schema chung của Gateway."""
        required = ("temp", "hum", "light", "fan_state", "mode")
        if not all(k in raw for k in required):
            return None

        ble_ok = self.use_mock or (time.time() - self._ble_last_seen < 15.0)
        normalized = {
            "device": str(raw.get("device", settings.CHILD_DEVICE_NAME)),
            "temp": round(float(raw["temp"]), 2),
            "hum": round(float(raw["hum"]), 2),
            "light": int(raw["light"]),
            "fan_state": bool(raw["fan_state"]),
            "mode": str(raw["mode"]),
            "ip": str(raw.get("ip", "192.168.1.105")),
            "ble_active": ble_ok,
            "source": source,
            "timestamp": int(time.time() * 1000),
        }
        return normalized

    def _publish_telemetry(self, normalized: Dict[str, Any]) -> None:
        with self._lock:
            self._latest_telemetry = normalized
        if self.on_telemetry:
            try:
                self.on_telemetry(normalized)
            except Exception as exc:
                logger.error(f"Lỗi trong callback on_telemetry: {exc}")

    # ==========================================
    # LUỒNG 1: GIẢ LẬP THIẾT BỊ (MOCK MODE)
    # ==========================================
    def _mock_loop(self) -> None:
        while self._running:
            with self._lock:
                if self._mock_spike_ticks > 0:
                    self._mock_temp = round(random.uniform(32.5, 35.0), 1)
                    self._mock_hum = round(random.uniform(78.0, 86.0), 1)
                    self._mock_spike_ticks -= 1
                else:
                    # Nếu quạt đang bật thì nhiệt độ giảm dần, ngược lại dao động quanh 28.5°C
                    delta = -0.25 if self._mock_fan else random.uniform(-0.2, 0.25)
                    self._mock_temp = round(max(24.0, min(31.5, self._mock_temp + delta)), 1)
                    self._mock_hum = round(max(45.0, min(75.0, self._mock_hum + random.uniform(-0.5, 0.5))), 1)

                self._mock_light = max(10, min(100, self._mock_light + random.randint(-2, 2)))

                # Mô phỏng logic tự động bật/tắt quạt theo ngưỡng (giống firmware trên mạch)
                if self._mock_mode == "AUTO":
                    if self._mock_temp >= settings.TEMP_HIGH_THRESHOLD:
                        self._mock_fan = True
                    elif self._mock_temp < settings.TEMP_HYSTERESIS:
                        self._mock_fan = False

                # Kiểm tra hàm giải mã gói tin BLE giả lập (T03)
                ble_str = f"T:{self._mock_temp},H:{self._mock_hum}"
                self._ble_telemetry = parse_ble_payload(ble_str)
                self._ble_active = self._ble_telemetry is not None

                raw_packet = {
                    "device": settings.CHILD_DEVICE_NAME,
                    "temp": self._mock_temp,
                    "hum": self._mock_hum,
                    "light": self._mock_light,
                    "fan_state": self._mock_fan,
                    "mode": self._mock_mode,
                    "ip": "127.0.0.1 (Mock)",
                }

            normalized = self._normalize_payload(raw_packet, source="mock")
            if normalized:
                self._publish_telemetry(normalized)

            time.sleep(settings.TELEMETRY_INTERVAL_SEC)

    # ==========================================
    # LUỒNG 2: ĐỌC SERIAL TỪ YOLO UNO THẬT
    # ==========================================
    def _serial_loop(self) -> None:
        while self._running:
            if not self._serial_conn or not self._serial_conn.is_open:
                try:
                    self._serial_conn = serial.Serial(self.port, self.baudrate, timeout=1.0)
                    logger.info(f"Đã kết nối thành công cổng Serial {self.port}")
                except Exception as exc:
                    logger.warning(f"Chưa mở được cổng {self.port} ({exc}). Thử lại sau 3s...")
                    time.sleep(3.0)
                    continue

            try:
                line = self._serial_conn.readline().decode("utf-8", errors="ignore").strip()
                if not line or not line.startswith("{"):
                    continue
                raw_json = json.loads(line)
                normalized = self._normalize_payload(raw_json, source="serial")
                if normalized:
                    self._publish_telemetry(normalized)
            except json.JSONDecodeError:
                logger.debug("Bỏ qua dòng Serial không phải JSON hợp lệ.")
            except Exception as exc:
                logger.error(f"Mất kết nối Serial ({exc}), đang kết nối lại...")
                try:
                    self._serial_conn.close()
                except Exception:
                    pass
                self._serial_conn = None
                time.sleep(2.0)

    # ==========================================
    # LUỒNG 3: QUÉT GÓI TIN BLE TỪ YOLO UNO (T03)
    # ==========================================
    def _ble_thread_entry(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(self._ble_scan_loop())

    async def _ble_scan_loop(self) -> None:
        while self._running:
            try:
                devices = await BleakScanner.discover(timeout=4.0, return_adv=True)
                for _, (device, adv_data) in devices.items():
                    name = device.name or adv_data.local_name or ""
                    if name == settings.BLE_DEVICE_NAME:
                        self._ble_last_seen = time.time()
                        self._ble_active = True
                        # Đọc Service Data nếu có phát kèm gói quảng bá
                        for _, payload_bytes in (adv_data.service_data or {}).items():
                            parsed = parse_ble_payload(payload_bytes.decode("utf-8", errors="ignore"))
                            if parsed:
                                self._ble_telemetry = parsed
                        logger.debug(f"[BLE T03] Nhận tín hiệu từ {name} (RSSI={adv_data.rssi})")
            except Exception as exc:
                logger.debug(f"Lỗi quét BLE: {exc}")
            await asyncio.sleep(2.0)


if __name__ == "__main__":
    # Kịch bản tự kiểm thử độc lập cho Buổi 3
    def _print_cb(data: Dict[str, Any]) -> None:
        print(f"[TELEMETRY] {json.dumps(data, ensure_ascii=False)}")

    bridge = DeviceBridge(use_mock=True, on_telemetry=_print_cb)
    bridge.start()

    try:
        time.sleep(5)
        print("\n>>> Gửi lệnh test bật quạt thủ công (setFan = True)...")
        bridge.send_command({"cmd": "setFan", "value": True})
        time.sleep(5)

        print("\n>>> Gửi lệnh test trả về chế độ tự động (setMode = AUTO)...")
        bridge.send_command({"cmd": "setMode", "value": "AUTO"})
        time.sleep(5)
    finally:
        bridge.stop()
