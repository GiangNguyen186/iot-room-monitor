"""CoreIOT MQTT Client with Multi-Device Sync (T15), Shared Attributes, and SQLite Store-and-Forward."""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Callable, Dict, Optional, Set

import paho.mqtt.client as mqtt

from gateway.config import settings
from gateway.storage.db_manager import DatabaseManager, PRIMARY_ROOM_ID

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)


class CoreIOTClient:
    """Two-way MQTT Gateway Client compliant with ThingsBoard / CoreIOT Gateway API (T08, T15)."""

    TOPIC_GATEWAY_ATTRIBUTES = "v1/devices/me/attributes"
    TOPIC_CHILD_ATTRIBUTES = "v1/gateway/attributes"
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
        db: Optional[DatabaseManager] = None,
        on_rpc_command: Optional[Callable[[str, Dict[str, Any]], Any]] = None,
        on_attribute_update: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        on_cloud_state_change: Optional[Callable[[bool, int], None]] = None,
    ):
        if not token or token in ("YOUR_GATEWAY_ACCESS_TOKEN", "DAN_ACCESS_TOKEN_CUA_BAN_VAO_DAY"):
            raise ValueError("COREIOT_GATEWAY_TOKEN chưa được cấu hình hợp lệ trong tệp .env!")

        self.host = host
        self.port = port
        self.token = token
        self.gateway_name = gateway_name
        self.child_device = child_device
        self.db = db
        self.on_rpc_command = on_rpc_command
        self.on_attribute_update = on_attribute_update
        self.on_cloud_state_change = on_cloud_state_change

        self._lock = threading.RLock()
        self.connected = False
        self._registered_devices: Set[str] = set()
        self._active_devices: Set[str] = {child_device}

        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"{self.gateway_name}_client",
        )
        self.client.username_pw_set(username=self.token)
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)

        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message

    @property
    def _child_registered(self) -> bool:
        with self._lock:
            return self.child_device in self._registered_devices

    @_child_registered.setter
    def _child_registered(self, val: bool) -> None:
        with self._lock:
            if val:
                self._registered_devices.add(self.child_device)
            else:
                self._registered_devices.clear()

    def set_rpc_handler(self, handler: Callable[[str, Dict[str, Any]], Any]) -> None:
        self.on_rpc_command = handler

    def set_known_devices(self, device_names: Set[str]) -> None:
        with self._lock:
            self._active_devices = set(device_names) or {self.child_device}

    def connect(self, timeout: float = 10.0) -> bool:
        logger.info("Connecting to CoreIOT (%s:%s)...", self.host, self.port)
        try:
            self.client.connect_async(self.host, self.port, keepalive=60)
            self.client.loop_start()
        except Exception as exc:
            logger.warning("CoreIOT initial connection deferred (%s); Store-and-Forward active.", exc)
            return False

        deadline = time.time() + timeout
        while not self.connected and time.time() < deadline:
            time.sleep(0.2)
        return self.connected

    def disconnect(self) -> None:
        with self._lock:
            to_disconnect = list(self._registered_devices)
        if self.connected:
            for dev in to_disconnect:
                self.disconnect_child_device(dev)
        self.client.loop_stop()
        self.client.disconnect()
        self.connected = False
        logger.info("Disconnected from CoreIOT.")

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code == 0:
            self.connected = True
            logger.info("Connected to CoreIOT (Gateway=%s).", self.gateway_name)
            self.client.subscribe(self.TOPIC_GATEWAY_RPC, qos=1)
            self.client.subscribe(self.TOPIC_CHILD_ATTRIBUTES, qos=1)
            self.client.publish(
                self.TOPIC_GATEWAY_ATTRIBUTES,
                json.dumps(
                    {
                        "status": "online",
                        "gateway": self.gateway_name,
                        "primary_device": self.child_device,
                        "protocol_version": "2.0",
                    }
                ),
                qos=1,
            )
            with self._lock:
                devices = list(self._active_devices)
            for dev in devices:
                self.register_child_device(dev)

            flushed = self.flush_outbox()
            if self.on_cloud_state_change:
                self.on_cloud_state_change(True, flushed)
        else:
            self.connected = False
            logger.error("CoreIOT connect failed, MQTT rc=%s", reason_code)

    def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties) -> None:
        was_connected = self.connected
        self.connected = False
        with self._lock:
            self._registered_devices.clear()
        logger.warning(
            "\n[CLOUD OFFLINE] CoreIOT MQTT disconnected (rc=%s) -> Buffering to SQLite offline_outbox...\n"
            "  (Note: if looping every ~2s, close duplicate gateway.main/local_dashboard processes.)\n",
            reason_code,
        )
        if was_connected and self.on_cloud_state_change:
            self.on_cloud_state_change(False, 0)

    def _on_message(self, client, userdata, msg) -> None:
        raw_payload = msg.payload.decode("utf-8", errors="ignore")
        if msg.topic == self.TOPIC_CHILD_ATTRIBUTES:
            self._handle_shared_attribute_message(raw_payload)
            return
        if msg.topic != self.TOPIC_GATEWAY_RPC:
            return

        try:
            packet = json.loads(raw_payload)
            target_device = packet.get("device") or self.child_device
            rpc_data = packet.get("data", {})
            req_id = rpc_data.get("id")
            method = rpc_data.get("method")
            params = rpc_data.get("params")
            is_query = method in ("getFan", "getStateFAN", "getValue")

            if not is_query:
                logger.info(
                    "\n==================== [DOWNLINK CMD: CoreIOT -> Gateway -> Device] ====================\n"
                    "  1) [RPC RX]   CoreIOT -> Gateway      | target=%s | id=%s | %s(%s)",
                    target_device,
                    req_id,
                    method,
                    json.dumps(params),
                )

            with self._lock:
                known = target_device in self._active_devices or target_device == self.child_device
            if not known:
                logger.warning("  [!] Ignoring RPC for unknown device '%s'\n", target_device)
                return

            response_data: Any = False
            if self.on_rpc_command and method:
                response_data = self.on_rpc_command(
                    target_device,
                    {"method": method, "params": params},
                )

            if req_id is not None:
                ack_payload = json.dumps(
                    {
                        "device": target_device,
                        "id": req_id,
                        "data": response_data,
                    }
                )
                self.client.publish(self.TOPIC_GATEWAY_RPC, ack_payload, qos=1)
                if is_query:
                    logger.debug("[RPC SYNC] %s id=%s -> %s", target_device, req_id, response_data)
                else:
                    logger.info(
                        "  3) [RPC TX]   Gateway -> CoreIOT      | target=%s | id=%s | result=%s\n"
                        "======================================================================================\n",
                        target_device,
                        req_id,
                        json.dumps(response_data),
                    )
        except Exception as exc:
            logger.error("Failed handling RPC message: %s", exc)

    def _handle_shared_attribute_message(self, raw_payload: str) -> None:
        try:
            packet = json.loads(raw_payload)
            device = packet.get("device")
            data = packet.get("data", {})
            if device and isinstance(data, dict) and self.on_attribute_update:
                self.on_attribute_update(device, data)
        except Exception as exc:
            logger.error("Failed handling shared attribute message: %s", exc)

    def register_child_device(self, device_name: Optional[str] = None, wait_ack: bool = False) -> bool:
        """Send v1/gateway/connect for dynamic CoreIOT child device sync (T15)."""
        target = device_name or self.child_device
        with self._lock:
            self._active_devices.add(target)
        if not self.connected:
            return False

        payload = json.dumps({"device": target, "type": "SmartRoomNode"})
        info = self.client.publish(self.TOPIC_GATEWAY_CONNECT, payload, qos=1)
        if wait_ack:
            try:
                info.wait_for_publish(timeout=3.0)
            except Exception:
                pass
        with self._lock:
            self._registered_devices.add(target)
        logger.info("[T15] Synced child device connect: %s", target)
        return info.rc == mqtt.MQTT_ERR_SUCCESS

    def disconnect_child_device(self, device_name: str) -> bool:
        """Notify CoreIOT that a child device is offline or removed."""
        with self._lock:
            self._registered_devices.discard(device_name)
        if not self.connected:
            return False
        payload = json.dumps({"device": device_name})
        info = self.client.publish(self.TOPIC_GATEWAY_DISCONNECT, payload, qos=1)
        return info.rc == mqtt.MQTT_ERR_SUCCESS

    def publish_attributes(self, device_name: str, attributes: Dict[str, Any]) -> bool:
        """Push child device attributes (mode, thresholds, IP, backend_type) to CoreIOT."""
        if not self.connected:
            return False
        payload = json.dumps({device_name: attributes})
        info = self.client.publish(self.TOPIC_CHILD_ATTRIBUTES, payload, qos=1)
        return info.rc == mqtt.MQTT_ERR_SUCCESS

    def build_telemetry_payload(
        self,
        telemetry: Dict[str, Any],
        ai_result: Optional[Dict[str, Any]] = None,
        gateway_latency_ms: float = 0.0,
    ) -> Dict[str, Any]:
        """Construct v2.0 CoreIOT Gateway telemetry envelope for a room/device."""
        device_name = str(telemetry.get("room_id") or telemetry.get("device") or self.child_device)
        ts_ms = int(telemetry.get("timestamp", time.time() * 1000))
        values: Dict[str, Any] = {
            "temperature": float(telemetry["temp"]),
            "humidity": float(telemetry["hum"]),
            "light": int(telemetry["light"]),
            "heat_index": float(telemetry.get("heat_index", telemetry["temp"])),
            "fan_state": bool(telemetry["fan_state"]),
            "mode": str(telemetry["mode"]),
            "ble_active": bool(telemetry.get("ble_active", False)),
            "source": str(telemetry.get("source", "unknown")),
            "edge_online": bool(telemetry.get("edge_online", True)),
            "sensor_ok": bool(telemetry.get("sensor_ok", True)),
            "seq_id": int(telemetry.get("seq_id", 0)),
            "packet_loss": float(telemetry.get("packet_loss_pct", 0.0)),
            "gateway_latency_ms": float(round(gateway_latency_ms, 2)),
            "room_type": str(telemetry.get("room_type", "hardware" if device_name == PRIMARY_ROOM_ID else "simulator")),
        }
        if telemetry.get("rssi_dbm") is not None:
            values["rssi"] = int(telemetry["rssi_dbm"])

        if ai_result:
            values["ai_status"] = str(ai_result.get("ai_status", "Normal"))
            values["ai_score"] = float(ai_result.get("ai_score", 0.0))
            if "ai_reason" in ai_result:
                values["ai_reason"] = str(ai_result["ai_reason"])

        return {device_name: [{"ts": ts_ms, "values": values}]}

    def publish_telemetry(
        self,
        telemetry: Dict[str, Any],
        ai_result: Optional[Dict[str, Any]] = None,
        gateway_latency_ms: float = 0.0,
    ) -> bool:
        """Publish telemetry live or buffer into SQLite offline_outbox if disconnected."""
        device_name = str(telemetry.get("room_id") or telemetry.get("device") or self.child_device)
        gateway_payload = self.build_telemetry_payload(
            telemetry=telemetry,
            ai_result=ai_result,
            gateway_latency_ms=gateway_latency_ms,
        )
        ts_ms = int(gateway_payload[device_name][0]["ts"])

        if not self.connected:
            if self.db is not None:
                self.db.enqueue_outbox(
                    room_id=device_name,
                    topic=self.TOPIC_GATEWAY_TELEMETRY,
                    payload_dict=gateway_payload,
                    ts_ms=ts_ms,
                )
            return False

        with self._lock:
            is_reg = device_name in self._registered_devices
        if not is_reg:
            self.register_child_device(device_name)

        raw_str = json.dumps(gateway_payload)
        info = self.client.publish(self.TOPIC_GATEWAY_TELEMETRY, raw_str, qos=1)
        if info.rc == mqtt.MQTT_ERR_SUCCESS:
            vals = gateway_payload[device_name][0]["values"]
            fan_txt = "ON" if vals["fan_state"] else "OFF"
            rssi_part = f" | RSSI={vals['rssi']}dBm" if "rssi" in vals else ""
            suffix = "\n" if device_name == PRIMARY_ROOM_ID else ""
            logger.info(
                "[UPLINK TX] %-13s | ch=%-9s | T=%5.1fC H=%5.1f%% L=%3d%% | Fan=%-3s (%-6s) | AI=%s (%.2f) | lat=%.1fms%s%s",
                device_name,
                vals["source"],
                vals["temperature"],
                vals["humidity"],
                vals["light"],
                fan_txt,
                vals["mode"],
                vals["ai_status"],
                vals["ai_score"],
                vals["gateway_latency_ms"],
                rssi_part,
                suffix,
            )
            return True

        if self.db is not None:
            self.db.enqueue_outbox(
                room_id=device_name,
                topic=self.TOPIC_GATEWAY_TELEMETRY,
                payload_dict=gateway_payload,
                ts_ms=ts_ms,
            )
        logger.error("Telemetry publish failed (rc=%s); buffered into offline_outbox.", info.rc)
        return False

    def flush_outbox(self, batch_size: int = 50) -> int:
        """Replay buffered Store-and-Forward MQTT packets FIFO once reconnected."""
        if not self.connected or self.db is None:
            return 0

        flushed_total = 0
        while self.connected:
            rows = self.db.peek_outbox(limit=batch_size)
            if not rows:
                break
            acked_ids = []
            for item in rows:
                try:
                    raw = json.dumps(item["payload"])
                    info = self.client.publish(item["topic"], raw, qos=1)
                    if info.rc == mqtt.MQTT_ERR_SUCCESS:
                        acked_ids.append(item["id"])
                    else:
                        self.db.mark_outbox_failed(item["id"], f"MQTT rc={info.rc}")
                        break
                except Exception as exc:
                    self.db.mark_outbox_failed(item["id"], str(exc))
                    break

            if acked_ids:
                self.db.delete_outbox_ids(acked_ids)
                flushed_total += len(acked_ids)
            if len(acked_ids) < len(rows):
                break

        if flushed_total > 0:
            logger.info("\n[Store-and-Forward] Replayed %d buffered packet(s) FIFO to CoreIOT.\n", flushed_total)
        return flushed_total
