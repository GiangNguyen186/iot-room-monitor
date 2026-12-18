"""Central IoT Gateway Orchestrator (T03, T08, T09, T10, T15, N06).

Coordinates:
- Multi-room synchronization (Primary ESP32-S3 hardware room + Python simulated rooms)
- Per-room AI anomaly detector sliding windows
- SQLite persistent storage (telemetry, Store-and-Forward outbox, N06 events, command audit)
- Two-way CoreIOT MQTT synchronization & RPC routing
- Optional embedded Local Web UI server lifecycle or shared-DB IPC
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import signal
import sys
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Dict, Optional

from gateway.ai.anomaly_detector import AnomalyDetector
from gateway.config import settings
from gateway.core.coreiot_client import CoreIOTClient
from gateway.core.device_bridge import DeviceBridge
from gateway.storage.db_manager import DatabaseManager, PRIMARY_ROOM_ID

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [GatewayMain] %(message)s",
)
logger = logging.getLogger(__name__)


_ORCH_LOCK_PATH = os.path.join(settings.DATA_DIR, "orchestrator.lock")


def is_orchestrator_locked() -> bool:
    """Return True when another host IoTGatewayOrchestrator process owns the hardware/MQTT lock."""
    try:
        os.makedirs(os.path.dirname(_ORCH_LOCK_PATH), exist_ok=True)
        with open(_ORCH_LOCK_PATH, "a+", encoding="utf-8") as fp:
            try:
                fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
                return False
            except BlockingIOError:
                return True
    except Exception:
        return False


def atomic_write_json(path: str, payload: Any) -> None:
    """Atomically dump JSON using PID + thread ID temp naming."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


class IoTGatewayOrchestrator:
    """Multi-room IoT Gateway Orchestrator backed by WAL SQLite and CoreIOT MQTT."""

    def __init__(
        self,
        db: Optional[DatabaseManager] = None,
        bridge: Optional[DeviceBridge] = None,
        cloud: Optional[CoreIOTClient] = None,
        lock_host: bool = False,
    ) -> None:
        self._lock = threading.RLock()
        self._io_lock = threading.Lock()
        self._ui_cmd_lock = threading.Lock()
        self._running = False
        self._lock_host = lock_host
        self._host_lock_fp = None

        self._owns_db = db is None
        self.db = db or DatabaseManager()
        self._detectors: Dict[str, AnomalyDetector] = {}
        self._last_room_state: Dict[str, Dict[str, Any]] = {}
        self._event_cooldowns: Dict[str, float] = {}
        self._last_cloud_tx_ts: Dict[str, float] = {}
        self._last_auto_mode_ts: Dict[str, float] = {}
        self._last_primary_seen_ts = time.time()
        self._primary_offline_logged = False
        self._last_outbox_flush_ts = 0.0

        self.bridge = bridge or DeviceBridge(
            use_mock=settings.USE_MOCK_DEVICE,
            channel_mode=settings.GATEWAY_CHANNEL_MODE,
            on_telemetry=self._on_device_telemetry,
        )
        if bridge is not None:
            self.bridge.on_telemetry = self._on_device_telemetry

        self.cloud = cloud or self._create_cloud_client()
        self._sync_registered_rooms(initial=True)

    @property
    def _latest_snapshot(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            snap = self._last_room_state.get(PRIMARY_ROOM_ID)
            return dict(snap) if snap is not None else None

    def _update_local_cache(
        self,
        room_id: str,
        fan_val: Optional[bool] = None,
        mode_val: Optional[str] = None,
    ) -> None:
        with self._lock:
            st = self._last_room_state.get(room_id)
            if st is None:
                return
            if fan_val is not None:
                st["fan_state"] = fan_val
            if mode_val is not None:
                st["mode"] = mode_val

    def _create_cloud_client(self) -> Optional[CoreIOTClient]:
        try:
            return CoreIOTClient(
                db=self.db,
                on_rpc_command=self._on_cloud_rpc,
                on_attribute_update=self._on_cloud_attributes,
                on_cloud_state_change=self._on_cloud_state_change,
            )
        except ValueError as exc:
            logger.warning("CoreIOT disabled (%s). Gateway running in local persistence mode.", exc)
            return None

    def _get_detector(self, room_id: str) -> AnomalyDetector:
        with self._lock:
            det = self._detectors.get(room_id)
            if det is None:
                det = AnomalyDetector(consecutive_threshold=2)
                self._detectors[room_id] = det
            return det

    def _sync_registered_rooms(self, initial: bool = False) -> None:
        rooms = self.db.list_rooms(enabled_only=True)
        self.bridge.sync_rooms(rooms)

        room_ids = {r["room_id"] for r in rooms}
        with self._lock:
            # Drop stale detector windows for removed rooms
            for stale in list(self._detectors.keys()):
                if stale not in room_ids:
                    self._detectors.pop(stale, None)
                    self._last_room_state.pop(stale, None)
                    if self.cloud is not None:
                        self.cloud.disconnect_child_device(stale)

        if self.cloud is not None:
            prev_known = set(self.cloud._active_devices)
            self.cloud.set_known_devices(room_ids)
            if not initial and self.cloud.connected:
                for new_id in room_ids - prev_known:
                    self.cloud.register_child_device(new_id)
                for rm_id in prev_known - room_ids:
                    self.cloud.disconnect_child_device(rm_id)

    def _acquire_host_lock(self) -> bool:
        if not self._lock_host:
            return True
        os.makedirs(os.path.dirname(_ORCH_LOCK_PATH), exist_ok=True)
        fp = open(_ORCH_LOCK_PATH, "a+", encoding="utf-8")
        try:
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            fp.seek(0)
            fp.truncate()
            fp.write(str(os.getpid()))
            fp.flush()
            self._host_lock_fp = fp
            return True
        except BlockingIOError:
            fp.close()
            return False

    def _release_host_lock(self) -> None:
        if self._host_lock_fp is not None:
            try:
                fcntl.flock(self._host_lock_fp.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                self._host_lock_fp.close()
            except Exception:
                pass
            self._host_lock_fp = None

    def start(self) -> None:
        if not self._acquire_host_lock():
            logger.error(
                "[!] Another Gateway Orchestrator is already running (holding %s). "
                "Close old gateway.main / local_dashboard processes first!",
                _ORCH_LOCK_PATH,
            )
            return

        logger.info("=== STARTING MULTI-ROOM IOT GATEWAY ===")
        logger.info(
            "Gateway='%s', PrimaryRoom='%s', MockFallback=%s",
            settings.GATEWAY_DEVICE_NAME,
            PRIMARY_ROOM_ID,
            settings.USE_MOCK_DEVICE,
        )

        if self.cloud is not None:
            if self.cloud.connect(timeout=10.0):
                logger.info("CoreIOT MQTT connected and child rooms synced.")
            else:
                logger.warning("CoreIOT unavailable at startup; offline_outbox buffering enabled.")

        self._running = True
        self.bridge.start()

        try:
            while self._running:
                self._sync_registered_rooms()
                self._process_ui_command_queue()
                self._check_primary_hardware_health()
                if self.cloud is not None and self.cloud.connected:
                    now = time.time()
                    if now - self._last_outbox_flush_ts >= 5.0 and self.db.count_outbox() > 0:
                        self._last_outbox_flush_ts = now
                        self.cloud.flush_outbox(batch_size=30)
                self._flush_shared_state()
                time.sleep(0.4)
        except KeyboardInterrupt:
            logger.info("Received Ctrl+C shutdown signal.")
        finally:
            self.stop()

    def stop(self) -> None:
        if not self._running:
            self._release_host_lock()
            return
        self._running = False
        self.bridge.stop()
        if self.cloud is not None:
            self.cloud.disconnect()
        if self._owns_db:
            self.db.close()
        self._release_host_lock()
        logger.info("=== IOT GATEWAY STOPPED CLEANLY ===")

    def _check_primary_hardware_health(self) -> None:
        """Detect ESP32-S3 primary hardware offline timeout in non-mock hardware mode."""
        if settings.USE_MOCK_DEVICE:
            return
        now = time.time()
        elapsed = now - self._last_primary_seen_ts
        if elapsed > settings.EDGE_OFFLINE_TIMEOUT_SEC and not self._primary_offline_logged:
            self._primary_offline_logged = True
            self.db.insert_event(
                room_id=PRIMARY_ROOM_ID,
                category="EDGE_OFFLINE",
                severity="CRITICAL",
                message=f"Primary ESP32-S3 hardware silent for {elapsed:.1f}s (Serial & BLE unreachable).",
                details={"elapsed_sec": round(elapsed, 1)},
            )
            if self.cloud is not None and self.cloud.connected:
                self.cloud.disconnect_child_device(PRIMARY_ROOM_ID)

    def _record_event_with_cooldown(
        self,
        room_id: str,
        category: str,
        severity: str,
        message: str,
        details: Optional[Dict[str, Any]] = None,
        cooldown_sec: float = 20.0,
    ) -> None:
        key = f"{room_id}:{category}"
        now = time.time()
        with self._lock:
            last = self._event_cooldowns.get(key, 0.0)
            if now - last < cooldown_sec:
                return
            self._event_cooldowns[key] = now
        self.db.insert_event(
            room_id=room_id,
            category=category,
            severity=severity,
            message=message,
            details=details,
        )

    def _on_cloud_state_change(self, online: bool, replayed_count: int) -> None:
        if not online:
            self._record_event_with_cooldown(
                room_id=PRIMARY_ROOM_ID,
                category="CLOUD_OFFLINE",
                severity="WARNING",
                message="CoreIOT MQTT connection lost; enabling SQLite Store-and-Forward buffering.",
                cooldown_sec=30.0,
            )
        else:
            msg = (
                f"CoreIOT MQTT reconnected; replayed {replayed_count} buffered packet(s)."
                if replayed_count > 0
                else "CoreIOT MQTT connection established."
            )
            self._record_event_with_cooldown(
                room_id=PRIMARY_ROOM_ID,
                category="CLOUD_RECOVERED",
                severity="INFO",
                message=msg,
                details={"replayed_outbox": replayed_count},
                cooldown_sec=10.0,
            )

    def _on_device_telemetry(self, pkt: Dict[str, Any]) -> None:
        t_start = time.perf_counter()
        room_id = str(pkt.get("room_id") or pkt.get("device") or PRIMARY_ROOM_ID)
        room_cfg = self.db.get_room(room_id) or {}
        if room_id == PRIMARY_ROOM_ID and pkt.get("source") in ("serial", "ble"):
            self._last_primary_seen_ts = time.time()
            self._primary_offline_logged = False

        detector = self._get_detector(room_id)
        try:
            ai_res = detector.predict(pkt["temp"], pkt["hum"], light=pkt.get("light", 50.0))
        except TypeError:
            # Compatibility if running prior to Stage 4 detector signature expansion
            ai_res = detector.predict(pkt["temp"], pkt["hum"])

        gw_latency_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        ai_reason = str(ai_res.get("ai_reason") or ("Anomaly detected" if ai_res["ai_status"] == "Anomaly" else "Normal baseline"))
        enriched = {
            **pkt,
            "room_id": room_id,
            "ai_status": ai_res["ai_status"],
            "ai_score": ai_res["ai_score"],
            "ai_reason": ai_reason,
            "gateway_latency_ms": gw_latency_ms,
        }

        # Persist telemetry sample to SQLite
        self.db.insert_telemetry(
            room_id=room_id,
            temp=pkt["temp"],
            hum=pkt["hum"],
            light=pkt["light"],
            fan_state=pkt["fan_state"],
            mode=pkt["mode"],
            source=pkt.get("source", "unknown"),
            ai_status=ai_res["ai_status"],
            ai_score=ai_res["ai_score"],
            ai_reason=ai_reason,
            seq_id=pkt.get("seq_id", 0),
            edge_ts_ms=pkt.get("edge_ts_ms", 0),
            heat_index=pkt.get("heat_index", pkt["temp"]),
            rssi_dbm=pkt.get("rssi_dbm"),
            packet_loss_pct=pkt.get("packet_loss_pct", 0.0),
            sensor_ok=pkt.get("sensor_ok", True),
            gateway_latency_ms=gw_latency_ms,
        )

        # Evaluate N06 Events & channel failover transitions
        with self._lock:
            prev = self._last_room_state.get(room_id, {})
            self._last_room_state[room_id] = enriched

        if ai_res["ai_status"] == "Anomaly" and prev.get("ai_status") != "Anomaly":
            self._record_event_with_cooldown(
                room_id=room_id,
                category="AI_ANOMALY",
                severity="MAJOR",
                message=f"[{room_id}] AI Anomaly ({ai_reason}): T={pkt['temp']}°C, H={pkt['hum']}%, score={ai_res['ai_score']}",
                details={"temp": pkt["temp"], "hum": pkt["hum"], "ai_score": ai_res["ai_score"], "reason": ai_reason},
            )

        temp_thresh = float(room_cfg.get("temp_threshold", pkt.get("temp_threshold", settings.TEMP_HIGH_THRESHOLD)))
        if pkt["temp"] >= temp_thresh and not prev.get("over_temp_flag", False):
            enriched["over_temp_flag"] = True
            self._record_event_with_cooldown(
                room_id=room_id,
                category="OVER_TEMP",
                severity="CRITICAL",
                message=f"[{room_id}] Temperature {pkt['temp']}°C exceeded threshold {temp_thresh:.1f}°C.",
                details={"temp": pkt["temp"], "threshold": temp_thresh},
            )
        else:
            enriched["over_temp_flag"] = pkt["temp"] >= temp_thresh

        if not pkt.get("sensor_ok", True) and prev.get("sensor_ok", True):
            self._record_event_with_cooldown(
                room_id=room_id,
                category="SENSOR_FAULT",
                severity="CRITICAL",
                message=f"[{room_id}] Sensor communication fault detected (DHT20/ADC check failed).",
            )

        if room_id == PRIMARY_ROOM_ID and pkt.get("source") == "ble" and prev.get("source") == "serial":
            self._record_event_with_cooldown(
                room_id=room_id,
                category="BLE_FAILOVER",
                severity="WARNING",
                message=f"Serial link dropped; switched {room_id} automatically to BLE channel (RSSI={pkt.get('rssi_dbm')} dBm).",
                details={"rssi_dbm": pkt.get("rssi_dbm")},
            )

        with self._lock:
            self._last_room_state[room_id] = enriched

        if self.cloud is not None:
            with self._lock:
                self._last_cloud_tx_ts[room_id] = time.time()
            self.cloud.publish_telemetry(
                telemetry=enriched,
                ai_result={"ai_status": ai_res["ai_status"], "ai_score": ai_res["ai_score"], "ai_reason": ai_reason},
                gateway_latency_ms=gw_latency_ms,
            )

        self._flush_shared_state()

    def _on_cloud_rpc(self, device: str, rpc: Dict[str, Any]) -> Any:
        method = str(rpc.get("method", ""))
        params = rpc.get("params")
        room_id = device or PRIMARY_ROOM_ID
        cid = f"rpc-{uuid.uuid4().hex[:8]}"

        if method in ("getFan", "getStateFAN", "getValue"):
            latest = self.bridge.get_latest_telemetry(room_id) or {}
            return bool(latest.get("fan_state", False))

        if method in ("setFan", "setStateFAN", "setValue"):
            fan_val = params.lower() == "true" if isinstance(params, str) else bool(params)
            now = time.time()
            with self._lock:
                latest_state = dict(self._last_room_state.get(room_id) or {})
                tx_age = now - self._last_cloud_tx_ts.get(room_id, 0.0)
                auto_age = now - self._last_auto_mode_ts.get(room_id, 0.0)
            if latest_state.get("mode") == "AUTO" and not fan_val:
                room_cfg = self.db.get_room(room_id) or {}
                temp = latest_state.get("temp")
                hyst = float(room_cfg.get("temp_hysteresis", settings.TEMP_HYSTERESIS))
                if (temp is not None and temp > hyst and tx_age < 1.5) or (tx_age < 0.8 and auto_age < 3.0):
                    logger.info(
                        "[RuleChain Guard] Ignored automated Cloud setFan(false) for %s (mode=AUTO, T=%s, hyst=%.1f)",
                        room_id,
                        temp,
                        hyst,
                    )
                    return bool(latest_state.get("fan_state", False))

        self.db.log_command(
            cmd_id=cid,
            room_id=room_id,
            origin="coreiot_rpc",
            method=method,
            params=params,
            status="queued",
        )
        ok, lat_ms, detail = self.bridge.dispatch_command(
            room_id=room_id, method=method, params=params, cmd_id=cid
        )
        self.db.update_command_status(cid, "acked" if ok else "failed", latency_ms=lat_ms, detail=detail)
        logger.info(
            "  2) [DISPATCH] Gateway -> %-13s | status=%s | latency=%.2fms | %s",
            room_id,
            "ACK" if ok else "FAIL",
            lat_ms,
            detail,
        )

        if method in ("setFan", "setStateFAN", "setValue"):
            fan_val = params.lower() == "true" if isinstance(params, str) else bool(params)
            if ok:
                self._update_local_cache(room_id, fan_val=fan_val, mode_val="MANUAL")
                self._flush_shared_state()
            return fan_val
        if method == "setMode" and ok:
            mode_up = str(params).upper()
            if mode_up == "AUTO":
                with self._lock:
                    self._last_auto_mode_ts[room_id] = time.time()
            self._update_local_cache(room_id, mode_val=mode_up)
            self._flush_shared_state()
        if method == "setThreshold" and ok and isinstance(params, dict):
            self.db.update_room_config(
                room_id,
                temp_threshold=params.get("temp_high"),
                temp_hysteresis=params.get("temp_hyst"),
                light_threshold=params.get("light_low"),
            )
        return ok

    def _on_cloud_attributes(self, device: str, attrs: Dict[str, Any]) -> None:
        """Apply Shared Attribute changes sent from CoreIOT down to room config and edge."""
        room = self.db.get_room(device)
        if not room:
            return
        t_high = attrs.get("temp_threshold")
        t_hyst = attrs.get("temp_hysteresis")
        l_low = attrs.get("light_threshold")
        if any(v is not None for v in (t_high, t_hyst, l_low)):
            params = {
                "temp_high": float(t_high if t_high is not None else room["temp_threshold"]),
                "temp_hyst": float(t_hyst if t_hyst is not None else room["temp_hysteresis"]),
                "light_low": int(l_low if l_low is not None else room["light_threshold"]),
            }
            cid = f"attr-{uuid.uuid4().hex[:8]}"
            self.db.log_command(cid, device, "coreiot_attr", "setThreshold", params, status="queued")
            ok, lat_ms, detail = self.bridge.dispatch_command(device, "setThreshold", params, cmd_id=cid)
            self.db.update_command_status(cid, "acked" if ok else "failed", latency_ms=lat_ms, detail=detail)
            if ok:
                self.db.update_room_config(
                    device,
                    temp_threshold=params["temp_high"],
                    temp_hysteresis=params["temp_hyst"],
                    light_threshold=params["light_low"],
                )
        if "mode" in attrs and attrs["mode"] in ("AUTO", "MANUAL"):
            cid = f"attr-{uuid.uuid4().hex[:8]}"
            self.bridge.dispatch_command(device, "setMode", attrs["mode"], cmd_id=cid)

    def _process_ui_command_queue(self) -> None:
        """Execute UI commands queued safely via SQLite ui_commands + legacy JSON fallback."""
        with self._ui_cmd_lock:
            self._process_ui_command_queue_locked()

    def _process_ui_command_queue_locked(self) -> None:
        pending = self.db.fetch_pending_ui_commands(limit=50)
        for item in pending:
            cid = f"ui-{item['id']}"
            room_id = item["room_id"]
            method = item["method"]
            params = item["params"]
            origin = item.get("origin", "local_web")

            self.db.log_command(cid, room_id, origin, method, params, status="queued")
            ok, lat_ms, detail = self.bridge.dispatch_command(room_id, method, params, cmd_id=cid)
            self.db.update_command_status(cid, "acked" if ok else "failed", latency_ms=lat_ms, detail=detail)
            self.db.mark_ui_command(item["id"], "done" if ok else "failed")

            if ok:
                if method in ("setFan", "setStateFAN", "setValue"):
                    fan_val = params.lower() == "true" if isinstance(params, str) else bool(params)
                    self._update_local_cache(room_id, fan_val=fan_val, mode_val="MANUAL")
                    self._flush_shared_state()
                elif method == "setMode":
                    mode_up = str(params).upper()
                    if mode_up == "AUTO":
                        with self._lock:
                            self._last_auto_mode_ts[room_id] = time.time()
                    self._update_local_cache(room_id, mode_val=mode_up)
                    self._flush_shared_state()
                elif method == "setThreshold" and isinstance(params, dict):
                    self.db.update_room_config(
                        room_id,
                        temp_threshold=params.get("temp_high"),
                        temp_hysteresis=params.get("temp_hyst"),
                        light_threshold=params.get("light_low"),
                    )
                    if self.cloud is not None and self.cloud.connected:
                        self.cloud.publish_attributes(room_id, params)

        # Compatibility fallback for legacy ui_commands.json
        if os.path.exists(settings.UI_COMMANDS_PATH):
            try:
                with open(settings.UI_COMMANDS_PATH, "r", encoding="utf-8") as f:
                    cmds = json.load(f)
                os.remove(settings.UI_COMMANDS_PATH)
                if isinstance(cmds, list):
                    for c in cmds:
                        cmd = c.get("cmd")
                        val = c.get("value")
                        rid = c.get("room_id", PRIMARY_ROOM_ID)
                        if cmd == "simulateAnomaly":
                            self.bridge.trigger_mock_anomaly(ticks=6, room_id=rid)
                        elif cmd in ("setFan", "setMode"):
                            self.bridge.dispatch_command(rid, cmd, val)
            except Exception:
                pass

    def _flush_shared_state(self) -> None:
        """Write lightweight JSON snapshot for diagnostics and fast readers."""
        with self._lock:
            rooms_latest = {rid: dict(st) for rid, st in self._last_room_state.items()}
        primary = rooms_latest.get(PRIMARY_ROOM_ID)
        snapshot = {
            "latest": primary,
            "rooms": rooms_latest,
            "outbox_count": self.db.count_outbox(),
            "cloud_connected": bool(self.cloud.connected) if self.cloud else False,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        with self._io_lock:
            atomic_write_json(settings.SHARED_STATE_PATH, snapshot)


def main() -> None:
    orchestrator = IoTGatewayOrchestrator(lock_host=True)

    def _signal_handler(sig, frame) -> None:
        orchestrator.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)

    orchestrator.start()


if __name__ == "__main__":
    main()
