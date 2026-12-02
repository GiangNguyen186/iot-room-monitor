import json
import logging
import time
from typing import Any, Dict, Optional

import paho.mqtt.client as mqtt

from gateway.config import settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [CoreIOTClient] %(message)s",
)
logger = logging.getLogger(__name__)


class CoreIOTClient:
    """
    Khách hàng MQTT giao tiếp với CoreIOT theo chuẩn ThingsBoard Gateway API (T08, T15).
    Phiên bản Buổi 6: Hỗ trợ kết nối Gateway, tự động đăng ký thiết bị con và đẩy Telemetry + AI.
    """

    TOPIC_GATEWAY_ATTRIBUTES = "v1/devices/me/attributes"
    TOPIC_GATEWAY_CONNECT = "v1/gateway/connect"
    TOPIC_GATEWAY_DISCONNECT = "v1/gateway/disconnect"
    TOPIC_GATEWAY_TELEMETRY = "v1/gateway/telemetry"

    def __init__(
        self,
        host: str = settings.COREIOT_HOST,
        port: int = settings.COREIOT_PORT,
        token: str = settings.COREIOT_GATEWAY_TOKEN,
        gateway_name: str = settings.GATEWAY_DEVICE_NAME,
        child_device: str = settings.CHILD_DEVICE_NAME,
    ):
        if not token or token in ("YOUR_GATEWAY_ACCESS_TOKEN", "DAN_ACCESS_TOKEN_CUA_BAN_VAO_DAY"):
            raise ValueError("COREIOT_GATEWAY_TOKEN chưa được cấu hình hợp lệ trong tệp .env!")

        self.host = host
        self.port = port
        self.token = token
        self.gateway_name = gateway_name
        self.child_device = child_device

        self.connected = False
        self._child_registered = False

        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"{self.gateway_name}_client",
        )
        self.client.username_pw_set(username=self.token)
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)

        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect

    def connect(self, timeout: float = 10.0) -> bool:
        """Kết nối tới CoreIOT MQTT Broker và khởi chạy vòng lặp mạng nền."""
        logger.info(f"Đang kết nối tới CoreIOT ({self.host}:{self.port})...")
        self.client.connect(self.host, self.port, keepalive=60)
        self.client.loop_start()

        deadline = time.time() + timeout
        while not self.connected and time.time() < deadline:
            time.sleep(0.2)

        return self.connected

    def disconnect(self) -> None:
        """Thông báo ngắt thiết bị con và đóng kết nối MQTT an toàn."""
        if self.connected and self._child_registered:
            try:
                payload = json.dumps({"device": self.child_device})
                self.client.publish(self.TOPIC_GATEWAY_DISCONNECT, payload, qos=1)
            except Exception:
                pass
        self.client.loop_stop()
        self.client.disconnect()
        self.connected = False
        logger.info("Đã ngắt kết nối CoreIOT.")

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code == 0:
            self.connected = True
            logger.info(f"Kết nối CoreIOT thành công (Gateway: {self.gateway_name}).")
            # Cập nhật trạng thái Gateway online và đăng ký thiết bị con YoloUNO_Room1
            self.client.publish(
                self.TOPIC_GATEWAY_ATTRIBUTES,
                json.dumps({"status": "online", "child_device": self.child_device}),
                qos=1,
            )
            self.register_child_device(self.child_device)
        else:
            self.connected = False
            logger.error(f"Kết nối CoreIOT thất bại, mã lỗi MQTT: {reason_code}")

    def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties) -> None:
        self.connected = False
        self._child_registered = False
        logger.warning(f"Mất kết nối tới CoreIOT (reason_code={reason_code}). Đang chờ tự kết nối lại...")

    def register_child_device(self, device_name: Optional[str] = None) -> bool:
        """Gửi bản tin v1/gateway/connect để CoreIOT tự động tạo/đồng bộ thiết bị con (T15)."""
        target = device_name or self.child_device
        if not self.connected:
            logger.warning("Chưa kết nối MQTT, không thể đăng ký thiết bị con.")
            return False

        payload = json.dumps({"device": target})
        info = self.client.publish(self.TOPIC_GATEWAY_CONNECT, payload, qos=1)
        info.wait_for_publish(timeout=5.0)
        self._child_registered = True
        logger.info(f"[T15] Đã gửi yêu cầu đồng bộ thiết bị con: {payload}")
        return True

    def publish_telemetry(
        self,
        telemetry: Dict[str, Any],
        ai_result: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """
        Đóng gói và đẩy dữ liệu cảm biến + kết quả AI lên topic v1/gateway/telemetry (T08, T15).
        """
        if not self.connected:
            logger.warning("Mất kết nối CoreIOT, bỏ qua gói telemetry hiện tại.")
            return False

        if not self._child_registered:
            self.register_child_device(self.child_device)

        ts_ms = int(telemetry.get("timestamp", time.time() * 1000))
        values: Dict[str, Any] = {
            "temperature": float(telemetry["temp"]),
            "humidity": float(telemetry["hum"]),
            "light": int(telemetry["light"]),
            "fan_state": bool(telemetry["fan_state"]),
            "mode": str(telemetry["mode"]),
            "ble_active": bool(telemetry.get("ble_active", False)),
        }

        if ai_result:
            values["ai_status"] = str(ai_result.get("ai_status", "Normal"))
            values["ai_score"] = float(ai_result.get("ai_score", 0.0))

        gateway_payload = {
            self.child_device: [
                {
                    "ts": ts_ms,
                    "values": values,
                }
            ]
        }

        raw_str = json.dumps(gateway_payload)
        info = self.client.publish(self.TOPIC_GATEWAY_TELEMETRY, raw_str, qos=1)
        if info.rc == mqtt.MQTT_ERR_SUCCESS:
            logger.info(f"[MQTT TX] {self.child_device} -> {json.dumps(values)}")
            return True

        logger.error(f"Gửi telemetry thất bại, mã lỗi paho: {info.rc}")
        return False


if __name__ == "__main__":
    # Kiểm thử tích hợp Uplink: DeviceBridge (Mock) + AnomalyDetector + CoreIOTClient
    from gateway.ai.anomaly_detector import AnomalyDetector
    from gateway.core.device_bridge import DeviceBridge

    detector = AnomalyDetector()
    cloud = CoreIOTClient()

    assert cloud.connect(), "Không thể kết nối tới CoreIOT!"

    def _handle_packet(pkt: Dict[str, Any]) -> None:
        ai_res = detector.predict(pkt["temp"], pkt["hum"])
        cloud.publish_telemetry(pkt, ai_res)

    bridge = DeviceBridge(use_mock=True, on_telemetry=_handle_packet)
    bridge.start()

    try:
        print("\n>>> Đang chạy đồng bộ dữ liệu lên CoreIOT trong 12 giây...")
        time.sleep(12)
    finally:
        bridge.stop()
        cloud.disconnect()
