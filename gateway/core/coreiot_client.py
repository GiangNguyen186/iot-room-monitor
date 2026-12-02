import json
import logging
import time
from typing import Any, Callable, Dict, Optional

import paho.mqtt.client as mqtt

from gateway.config import settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [CoreIOTClient] %(message)s",
)
logger = logging.getLogger(__name__)


class CoreIOTClient:
    """
    Khách hàng MQTT giao tiếp hai chiều với CoreIOT theo ThingsBoard Gateway API (T08, T15):
    - Uplink: Đăng ký thiết bị con (v1/gateway/connect) & đẩy Telemetry + AI (v1/gateway/telemetry).
    - Downlink: Nhận lệnh điều khiển từ xa (v1/gateway/rpc) & phản hồi trạng thái thực thi.
    """

    TOPIC_GATEWAY_ATTRIBUTES = "v1/devices/me/attributes"
    TOPIC_GATEWAY_CONNECT = "v1/gateway/connect"
    TOPIC_GATEWAY_DISCONNECT = "v1/gateway/disconnect"
    TOPIC_GATEWAY_TELEMETRY = "v1/gateway/telemetry"
    TOPIC_GATEWAY_RPC = "v1/gateway/rpc"

    def __init__(
        self,
        host: str = settings.COREIOT_HOST,
        port: int = settings.COREIOT_PORT,
        token: str = settings.COREIOT_GATEWAY_TOKEN,
        gateway_name: str = settings.GATEWAY_DEVICE_NAME,
        child_device: str = settings.CHILD_DEVICE_NAME,
        on_rpc_command: Optional[Callable[[str, Dict[str, Any]], Any]] = None,
    ):
        if not token or token in ("YOUR_GATEWAY_ACCESS_TOKEN", "DAN_ACCESS_TOKEN_CUA_BAN_VAO_DAY"):
            raise ValueError("COREIOT_GATEWAY_TOKEN chưa được cấu hình hợp lệ trong tệp .env!")

        self.host = host
        self.port = port
        self.token = token
        self.gateway_name = gateway_name
        self.child_device = child_device
        self.on_rpc_command = on_rpc_command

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
        self.client.on_message = self._on_message

    def set_rpc_handler(self, handler: Callable[[str, Dict[str, Any]], Any]) -> None:
        """Gán hàm xử lý khi có lệnh RPC từ CoreIOT gửi xuống."""
        self.on_rpc_command = handler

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

            self.client.subscribe(self.TOPIC_GATEWAY_RPC, qos=1)
            logger.info(f"Đã đăng ký nhận lệnh tại topic: {self.TOPIC_GATEWAY_RPC}")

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

    def _on_message(self, client, userdata, msg) -> None:
        """Xử lý bản tin RPC từ CoreIOT gửi xuống cho thiết bị con."""
        if msg.topic != self.TOPIC_GATEWAY_RPC:
            return

        raw_payload = msg.payload.decode("utf-8", errors="ignore")
        logger.info(f"[RPC RX] Nhận bản tin từ CoreIOT: {raw_payload}")

        try:
            packet = json.loads(raw_payload)
            target_device = packet.get("device")
            rpc_data = packet.get("data", {})
            req_id = rpc_data.get("id")
            method = rpc_data.get("method")
            params = rpc_data.get("params")

            if target_device != self.child_device:
                logger.warning(f"Bỏ qua RPC không thuộc thiết bị {self.child_device}: {target_device}")
                return

            response_data: Any = False
            if self.on_rpc_command and method:
                response_data = self.on_rpc_command(
                    target_device,
                    {"method": method, "params": params},
                )
            else:
                logger.warning("Chưa cấu hình on_rpc_command hoặc thiếu trường 'method'.")

            # Gửi phản hồi kèm đúng request_id (trả về Boolean/giá trị khớp với Single Switch)
            if req_id is not None:
                ack_payload = json.dumps(
                    {
                        "device": target_device,
                        "id": req_id,
                        "data": response_data,
                    }
                )
                self.client.publish(self.TOPIC_GATEWAY_RPC, ack_payload, qos=1)
                logger.info(f"[RPC TX] Đã phản hồi xác nhận về CoreIOT: {ack_payload}")

        except Exception as exc:
            logger.error(f"Lỗi khi xử lý bản tin RPC: {exc}")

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
        """Đóng gói và đẩy dữ liệu cảm biến + kết quả AI lên topic v1/gateway/telemetry."""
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
    # Kiểm thử luồng hai chiều (Telemetry Uplink + RPC Downlink) trong 60 giây
    from gateway.ai.anomaly_detector import AnomalyDetector
    from gateway.core.device_bridge import DeviceBridge

    detector = AnomalyDetector()
    bridge = DeviceBridge(use_mock=True)
    cloud = CoreIOTClient()

    def _handle_rpc(device: str, rpc: Dict[str, Any]) -> Any:
        method = rpc.get("method", "")
        params = rpc.get("params")

        if method in ("setFan", "setStateFAN", "setValue"):
            fan_val = params.lower() == "true" if isinstance(params, str) else bool(params)
            bridge.send_command({"cmd": "setFan", "value": fan_val})
            return fan_val

        if method in ("getFan", "getStateFAN", "getValue"):
            latest = bridge.get_latest_telemetry() or {}
            return bool(latest.get("fan_state", False))

        if method == "setMode":
            mode_val = str(params).upper()
            ok = bridge.send_command({"cmd": "setMode", "value": mode_val})
            return ok

        return False

    cloud.set_rpc_handler(_handle_rpc)
    assert cloud.connect(), "Không thể kết nối tới CoreIOT!"

    def _on_telemetry(pkt: Dict[str, Any]) -> None:
        ai_res = detector.predict(pkt["temp"], pkt["hum"])
        cloud.publish_telemetry(pkt, ai_res)

    bridge.on_telemetry = _on_telemetry
    bridge.start()

    try:
        print("\n>>> Gateway đang chạy 60 giây. Hãy gạt công tắc trên Dashboard CoreIOT để kiểm tra RPC...")
        time.sleep(60)
    finally:
        bridge.stop()
        cloud.disconnect()
