import json
import logging
import os
import signal
import sys
import threading
import time
from collections import deque
from datetime import datetime
from typing import Any, Deque, Dict, List, Optional

from gateway.ai.anomaly_detector import AnomalyDetector
from gateway.config import settings
from gateway.core.coreiot_client import CoreIOTClient
from gateway.core.device_bridge import DeviceBridge

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [GatewayMain] %(message)s",
)
logger = logging.getLogger(__name__)

UI_COMMANDS_PATH = os.path.join(settings.BASE_DIR, "config", "ui_commands.json")


def atomic_write_json(path: str, payload: Any) -> None:
    """Ghi dữ liệu JSON theo cơ chế atomic với tên tệp tạm riêng theo từng luồng."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


class IoTGatewayOrchestrator:
    """
    Bộ điều phối trung tâm của tầng IoT Gateway cục bộ (T03, T08, T09, T10, T15).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._io_lock = threading.Lock()
        self._running = False

        self.detector = AnomalyDetector(consecutive_threshold=2)
        self.bridge = DeviceBridge(on_telemetry=self._on_device_telemetry)
        self.cloud = CoreIOTClient(on_rpc_command=self._on_cloud_rpc)

        self._latest_snapshot: Optional[Dict[str, Any]] = None
        self._history: Deque[Dict[str, Any]] = deque(maxlen=60)
        self._event_logs: Deque[Dict[str, Any]] = deque(maxlen=30)
        self._last_ai_status = "Normal"

    def start(self) -> None:
        """Khởi động kết nối Cloud và các luồng giao tiếp thiết bị biên."""
        logger.info("=== KHỞI ĐỘNG HỆ THỐNG IOT GATEWAY CỤC BỘ ===")
        logger.info(
            f"Cấu hình: Gateway='{settings.GATEWAY_DEVICE_NAME}', "
            f"Device='{settings.CHILD_DEVICE_NAME}', Mock={settings.USE_MOCK_DEVICE}"
        )

        if self.cloud.connect(timeout=10.0):
            logger.info("Đã sẵn sàng đồng bộ hai chiều với CoreIOT Cloud.")
        else:
            logger.warning("Chưa kết nối được CoreIOT lúc khởi động; Gateway sẽ tự thử lại ngầm.")

        self._running = True
        self.bridge.start()

        try:
            while self._running:
                self._process_ui_command_queue()
                self._flush_shared_state()
                time.sleep(0.4)
        except KeyboardInterrupt:
            logger.info("Nhận tín hiệu dừng từ bàn phím (Ctrl+C)...")
        finally:
            self.stop()

    def stop(self) -> None:
        """Dừng gọn gàng toàn bộ các tiến trình con."""
        if not self._running:
            return
        self._running = False
        logger.info("Đang dừng các mô-đun Gateway...")
        self.bridge.stop()
        self.cloud.disconnect()
        logger.info("=== ĐÃ DỪNG IOT GATEWAY AN TOÀN ===")

    def _on_device_telemetry(self, pkt: Dict[str, Any]) -> None:
        """Callback xử lý mỗi khi có gói dữ liệu mới từ Yolo UNO."""
        ai_res = self.detector.predict(pkt["temp"], pkt["hum"])
        now_str = datetime.now().strftime("%H:%M:%S")

        record = {
            "time": now_str,
            "temp": pkt["temp"],
            "hum": pkt["hum"],
            "light": pkt["light"],
            "fan_state": pkt["fan_state"],
            "mode": pkt["mode"],
            "ip": pkt.get("ip", "N/A"),
            "ble_active": pkt.get("ble_active", False),
            "source": pkt.get("source", "mock"),
            "ai_status": ai_res["ai_status"],
            "ai_score": ai_res["ai_score"],
        }

        with self._lock:
            self._latest_snapshot = record
            self._history.append(
                {
                    "Thời gian": now_str,
                    "Nhiệt độ (°C)": pkt["temp"],
                    "Độ ẩm (%)": pkt["hum"],
                }
            )

            if ai_res["ai_status"] == "Anomaly" and self._last_ai_status != "Anomaly":
                self._event_logs.appendleft(
                    {
                        "Thời điểm": now_str,
                        "Loại sự kiện": "AI Anomaly Detected",
                        "Nhiệt độ (°C)": pkt["temp"],
                        "Độ ẩm (%)": pkt["hum"],
                        "Điểm AI": ai_res["ai_score"],
                        "Trạng thái quạt": "BẬT" if pkt["fan_state"] else "TẮT",
                    }
                )
                logger.warning(
                    f"[AI ALERT] Phát hiện bất thường môi trường: "
                    f"Temp={pkt['temp']}°C, Hum={pkt['hum']}%, Score={ai_res['ai_score']}"
                )
            self._last_ai_status = ai_res["ai_status"]

        self.cloud.publish_telemetry(pkt, ai_res)
        self._flush_shared_state()

    def _on_cloud_rpc(self, device: str, rpc: Dict[str, Any]) -> Any:
        """Callback xử lý lệnh điều khiển từ xa (RPC) gửi từ CoreIOT Dashboard hoặc RuleChain."""
        method = str(rpc.get("method", ""))
        params = rpc.get("params")
        logger.info(f"[CLOUD RPC] Thực thi lệnh '{method}' với tham số '{params}'")

        if method in ("setFan", "setStateFAN", "setValue"):
            fan_val = params.lower() == "true" if isinstance(params, str) else bool(params)
            ok = self.bridge.send_command({"cmd": "setFan", "value": fan_val})
            if ok:
                self._update_local_fan_cache(fan_val=fan_val, mode_val="MANUAL")
            return fan_val

        if method in ("getFan", "getStateFAN", "getValue"):
            with self._lock:
                if self._latest_snapshot is not None:
                    return bool(self._latest_snapshot.get("fan_state", False))
            latest = self.bridge.get_latest_telemetry() or {}
            return bool(latest.get("fan_state", False))

        if method == "setMode":
            mode_val = str(params).upper()
            ok = self.bridge.send_command({"cmd": "setMode", "value": mode_val})
            if ok:
                self._update_local_fan_cache(mode_val=mode_val)
            return ok

        logger.warning(f"Phương thức RPC chưa hỗ trợ: {method}")
        return False

    def _process_ui_command_queue(self) -> None:
        """Đọc và thực thi các lệnh bấm nút từ giao diện Streamlit cục bộ (T10)."""
        if not os.path.exists(UI_COMMANDS_PATH):
            return

        commands: List[Dict[str, Any]] = []
        try:
            with open(UI_COMMANDS_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
                if isinstance(raw, list):
                    commands = raw
            os.remove(UI_COMMANDS_PATH)
        except Exception:
            return

        for item in commands:
            cmd = item.get("cmd")
            val = item.get("value")
            logger.info(f"[LOCAL UI CMD] Nhận lệnh từ Streamlit: {cmd}={val}")

            if cmd == "simulateAnomaly":
                self.bridge.trigger_mock_anomaly(ticks=6)
            elif cmd in ("setFan", "setMode"):
                ok = self.bridge.send_command({"cmd": cmd, "value": val})
                if ok and cmd == "setFan":
                    self._update_local_fan_cache(fan_val=bool(val), mode_val="MANUAL")
                elif ok and cmd == "setMode":
                    self._update_local_fan_cache(mode_val=str(val).upper())

    def _update_local_fan_cache(
        self, fan_val: Optional[bool] = None, mode_val: Optional[str] = None
    ) -> None:
        """Cập nhật tức thì trạng thái chia sẻ cho UI mà không cần đợi chu kỳ cảm biến tiếp theo."""
        with self._lock:
            if self._latest_snapshot is None:
                return
            if fan_val is not None:
                self._latest_snapshot["fan_state"] = fan_val
            if mode_val is not None:
                self._latest_snapshot["mode"] = mode_val
        self._flush_shared_state()

    def _flush_shared_state(self) -> None:
        """Xuất snapshot trạng thái mới nhất ra tệp chia sẻ cho Streamlit Dashboard."""
        with self._lock:
            if self._latest_snapshot is None:
                return
            snapshot = {
                "latest": dict(self._latest_snapshot),
                "history": list(self._history),
                "events": list(self._event_logs),
            }
        with self._io_lock:
            atomic_write_json(settings.SHARED_STATE_PATH, snapshot)


def main() -> None:
    orchestrator = IoTGatewayOrchestrator()

    def _signal_handler(sig, frame) -> None:
        orchestrator.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)

    orchestrator.start()


if __name__ == "__main__":
    main()
