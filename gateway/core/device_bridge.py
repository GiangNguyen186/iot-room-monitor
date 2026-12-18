"""Multi-room Device Bridge for SmartRoom IoT Gateway (T03, T08).

Manages:
1. Primary Room (YoloUNO_Room1): Real ESP32-S3 hardware via Serial USB + BLE failover
   (or optional PC dev mock fallback when hardware is disconnected & USE_MOCK_DEVICE=true).
2. Additional Simulated Rooms: Independent Python thermal/environment simulators
   registered dynamically through SQLite Room Registry.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import random
import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

import serial
from bleak import BleakClient, BleakScanner

from gateway.config import settings
from gateway.storage.db_manager import PRIMARY_ROOM_ID

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [DeviceBridge] %(message)s",
)
logger = logging.getLogger(__name__)


def compute_heat_index_c(temp_c: float, hum_pct: float) -> float:
    """Compute NOAA/Rothfusz heat index in Celsius matching ESP32-S3 firmware."""
    temp_f = temp_c * 1.8 + 32.0
    if temp_f < 80.0:
        hi_f = 0.5 * (temp_f + 61.0 + ((temp_f - 68.0) * 1.2) + (hum_pct * 0.094))
        return round((hi_f - 32.0) / 1.8, 1)
    hi_f = (
        -42.379
        + 2.04901523 * temp_f
        + 10.14333127 * hum_pct
        - 0.22475541 * temp_f * hum_pct
        - 0.00683783 * temp_f * temp_f
        - 0.05481717 * hum_pct * hum_pct
        + 0.00122874 * temp_f * temp_f * hum_pct
        + 0.00085282 * temp_f * hum_pct * hum_pct
        - 0.00000199 * temp_f * temp_f * hum_pct * hum_pct
    )
    return round((hi_f - 32.0) / 1.8, 1)


def parse_ble_payload(raw_text: str) -> Optional[Dict[str, Any]]:
    """Decode BLE payload across GATT JSON, Key-Value Advertising, and Compact CSV formats.

    Supported formats:
    1) GATT JSON: {"d":"YoloUNO_Room1","s":104,"t":28.6,"h":63.4,"l":58,"f":0,"m":"A","ok":1}
    2) Key-Value: "T:28.5,H:62.0" or "T:28.5,H:62.0,L:58,F:0,M:A,S:104"
    3) Compact Scan Response CSV: "28.6,63.4,58,0,A,104"
    """
    text = (raw_text or "").strip()
    if not text:
        return None

    # Format 1: Compact GATT JSON
    if text.startswith("{"):
        try:
            obj = json.loads(text)
            if "t" in obj and "h" in obj:
                mode_raw = str(obj.get("m", "A")).upper()
                parsed_gatt: Dict[str, Any] = {
                    "device": str(obj.get("d", PRIMARY_ROOM_ID)),
                    "seq_id": int(obj.get("s", 0)),
                    "temp": round(float(obj["t"]), 2),
                    "hum": round(float(obj["h"]), 2),
                    "light": int(obj.get("l", 50)),
                    "fan_state": bool(obj.get("f", 0)),
                    "mode": "AUTO" if mode_raw in ("A", "AUTO") else "MANUAL",
                    "sensor_ok": bool(obj.get("ok", 1)),
                }
                if obj.get("r") is not None:
                    parsed_gatt["rssi_dbm"] = int(obj["r"])
                return parsed_gatt
            if "temp" in obj and "hum" in obj:
                parsed_full: Dict[str, Any] = {
                    "device": str(obj.get("device", PRIMARY_ROOM_ID)),
                    "seq_id": int(obj.get("seq_id", 0)),
                    "temp": round(float(obj["temp"]), 2),
                    "hum": round(float(obj["hum"]), 2),
                    "light": int(obj.get("light", 50)),
                    "fan_state": bool(obj.get("fan_state", False)),
                    "mode": str(obj.get("mode", "AUTO")),
                    "sensor_ok": bool(obj.get("sensor_ok", True)),
                }
                raw_rssi = obj.get("rssi_dbm", obj.get("r"))
                if raw_rssi is not None:
                    parsed_full["rssi_dbm"] = int(raw_rssi)
                return parsed_full
        except Exception:
            return None

    # Format 2: Key-Value ("T:28.5,H:62.0[,L:58,F:0,M:A,S:104]")
    if ":" in text:
        try:
            data: Dict[str, Any] = {}
            for part in text.split(","):
                if ":" not in part:
                    continue
                key, val = part.split(":", 1)
                k = key.strip().upper()
                v = val.strip()
                if k == "T":
                    data["temp"] = round(float(v), 2)
                elif k == "H":
                    data["hum"] = round(float(v), 2)
                elif k == "L":
                    data["light"] = int(float(v))
                elif k == "F":
                    data["fan_state"] = v in ("1", "true", "ON", "on")
                elif k == "M":
                    data["mode"] = "AUTO" if v.upper() in ("A", "AUTO") else "MANUAL"
                elif k == "S":
                    data["seq_id"] = int(v)
            if "temp" in data and "hum" in data:
                return data
        except Exception:
            return None

    # Format 3: Compact CSV from 0xFFE0 Scan Response ("28.6,63.4,58,0,A,104")
    parts = [p.strip() for p in text.split(",")]
    if len(parts) >= 2:
        try:
            parsed: Dict[str, Any] = {
                "temp": round(float(parts[0]), 2),
                "hum": round(float(parts[1]), 2),
            }
            if len(parts) >= 3:
                parsed["light"] = int(float(parts[2]))
            if len(parts) >= 4:
                parsed["fan_state"] = parts[3] in ("1", "true", "ON")
            if len(parts) >= 5:
                parsed["mode"] = "AUTO" if parts[4].upper() in ("A", "AUTO") else "MANUAL"
            if len(parts) >= 6:
                parsed["seq_id"] = int(parts[5])
            return parsed
        except Exception:
            return None

    return None


class BleLinkTracker:
    """Computes rolling packet loss rate from monotonic BLE seq_id values."""

    def __init__(self, window_size: int = 50) -> None:
        self._last_seq: Optional[int] = None
        self._received_total = 0
        self._missed_total = 0
        self._window: Deque[Tuple[int, int]] = deque(maxlen=window_size)

    def observe(self, seq_id: int) -> float:
        if seq_id <= 0:
            return self.packet_loss_pct
        if self._last_seq is None or seq_id <= self._last_seq:
            # Initial sample or MCU reset
            self._last_seq = seq_id
            self._received_total += 1
            self._window.append((1, 0))
            return self.packet_loss_pct

        gap = seq_id - self._last_seq - 1
        self._last_seq = seq_id
        self._received_total += 1
        self._missed_total += gap
        self._window.append((1, gap))
        return self.packet_loss_pct

    @property
    def packet_loss_pct(self) -> float:
        recv = sum(x[0] for x in self._window)
        miss = sum(x[1] for x in self._window)
        total = recv + miss
        if total <= 0:
            return 0.0
        return round((miss / total) * 100.0, 2)


_PROFILE_BASELINES: Dict[str, Tuple[float, float, int, float]] = {
    # profile: (base_temp, base_hum, base_light, cooling_rate)
    "hardware_node": (27.8, 62.0, 68, 0.30),
    "living_room": (27.5, 63.0, 65, 0.28),
    "bedroom": (26.2, 60.0, 42, 0.32),
    "study_room": (27.9, 59.0, 78, 0.30),
    "server_closet": (29.4, 49.0, 35, 0.42),
    "lab_room": (28.3, 64.0, 82, 0.35),
}


class SimulatedRoomRunner:
    """Stateful Python environment simulator for an individual smart room."""

    def __init__(
        self,
        room_cfg: Dict[str, Any],
        seed_offset: int = 0,
    ) -> None:
        self.room_id = room_cfg["room_id"]
        self.profile = room_cfg.get("profile", "living_room")
        base_t, base_h, base_l, cool = _PROFILE_BASELINES.get(
            self.profile, _PROFILE_BASELINES["living_room"]
        )
        self._rng = random.Random(abs(hash(self.room_id)) % 10000 + seed_offset)
        self.temp = round(base_t + self._rng.uniform(-0.6, 0.6), 2)
        self.hum = round(base_h + self._rng.uniform(-2.0, 2.0), 2)
        self.light = int(max(5, min(100, base_l + self._rng.randint(-6, 6))))
        self._cool_rate = cool

        self.fan_state = False
        self.mode = "AUTO"
        self.sensor_ok = True
        self.seq_id = 0

        self.temp_threshold = float(room_cfg.get("temp_threshold", settings.TEMP_HIGH_THRESHOLD))
        self.temp_hysteresis = float(room_cfg.get("temp_hysteresis", settings.TEMP_HYSTERESIS))
        self.light_threshold = int(room_cfg.get("light_threshold", settings.LIGHT_LOW_THRESHOLD))
        self.scenario = str(room_cfg.get("sim_scenario", "normal"))
        self._last_db_scenario = self.scenario
        self._scenario_ticks = 0
        self._tick_phase = self._rng.uniform(0.0, math.pi * 2.0)

    def update_config(self, room_cfg: Dict[str, Any]) -> None:
        self.profile = room_cfg.get("profile", self.profile)
        self.temp_threshold = float(room_cfg.get("temp_threshold", self.temp_threshold))
        self.temp_hysteresis = float(room_cfg.get("temp_hysteresis", self.temp_hysteresis))
        self.light_threshold = int(room_cfg.get("light_threshold", self.light_threshold))
        db_sc = str(room_cfg.get("sim_scenario", "normal"))
        if db_sc != self._last_db_scenario:
            self._last_db_scenario = db_sc
            self.trigger_scenario(db_sc, ticks=8 if db_sc != "normal" else 0)

    def trigger_scenario(self, scenario: str, ticks: int = 8) -> None:
        self.scenario = scenario
        self._scenario_ticks = ticks if scenario != "normal" else 0
        self.sensor_ok = scenario != "sensor_fault"

    def apply_command(self, method: str, params: Any) -> Tuple[bool, str]:
        if method in ("setFan", "setStateFAN", "setValue"):
            val = params.lower() == "true" if isinstance(params, str) else bool(params)
            self.fan_state = val
            self.mode = "MANUAL"
            return True, f"Simulator set fan={val}, mode=MANUAL"
        if method == "setMode":
            m = str(params).upper()
            if m not in ("AUTO", "MANUAL"):
                return False, f"Invalid mode '{m}'"
            self.mode = m
            return True, f"Simulator set mode={m}"
        if method == "setThreshold" and isinstance(params, dict):
            th = float(params.get("temp_high", self.temp_threshold))
            hy = float(params.get("temp_hyst", self.temp_hysteresis))
            ll = int(params.get("light_low", self.light_threshold))
            if hy > th or not (0 <= ll <= 100):
                return False, "Invalid threshold bounds"
            self.temp_threshold = th
            self.temp_hysteresis = hy
            self.light_threshold = ll
            return True, f"Simulator thresholds updated ({th}/{hy}/{ll})"
        if method == "simInject":
            sc = str(params.get("scenario", "heat_spike")) if isinstance(params, dict) else str(params)
            ticks = int(params.get("ticks", 8)) if isinstance(params, dict) else 8
            self.trigger_scenario(sc, ticks=ticks)
            return True, f"Scenario '{sc}' active for {ticks} ticks"
        if method == "simReset":
            self.trigger_scenario("normal", ticks=0)
            self.sensor_ok = True
            return True, "Simulator scenario reset to normal"
        return False, f"Unsupported method '{method}'"

    def step(self, source_label: str = "simulator") -> Dict[str, Any]:
        """Advance physical room model by one telemetry interval."""
        self.seq_id += 1
        self._tick_phase += 0.25
        base_t, base_h, base_l, _ = _PROFILE_BASELINES.get(
            self.profile, _PROFILE_BASELINES["living_room"]
        )

        if self.scenario != "normal" and self._scenario_ticks > 0:
            self._scenario_ticks -= 1
            if self.scenario == "heat_spike":
                # Rapid climb (+0.85..1.25 C/tick) to trigger Time-Series AI early warning BEFORE >30C
                self.temp = round(min(38.0, self.temp + self._rng.uniform(0.85, 1.25)), 2)
                self.hum = round(min(92.0, self.hum + self._rng.uniform(1.6, 2.8)), 2)
                self.sensor_ok = True
            elif self.scenario == "over_temp":
                self.temp = round(max(32.8, min(37.5, self.temp + self._rng.uniform(0.3, 1.0))), 2)
                self.hum = round(max(55.0, min(88.0, self.hum + self._rng.uniform(-0.4, 1.2))), 2)
                self.sensor_ok = True
            elif self.scenario == "humid_spike":
                self.hum = round(min(96.0, max(84.0, self.hum + self._rng.uniform(2.0, 4.0))), 2)
                self.temp = round(base_t + self._rng.uniform(-0.4, 0.8), 2)
                self.sensor_ok = True
            elif self.scenario == "low_light":
                self.light = int(self._rng.randint(5, 18))
                self.sensor_ok = True
            elif self.scenario == "sensor_fault":
                self.sensor_ok = False
            if self._scenario_ticks == 0:
                self.scenario = "normal"
                self.sensor_ok = True
        else:
            # Physical thermal drift toward room ambient + cooling when fan runs
            self.sensor_ok = True
            ambient_target = base_t + 0.55 * math.sin(self._tick_phase)
            heat_delta = (ambient_target - self.temp) * 0.14 + self._rng.gauss(0.0, 0.08)
            if self.fan_state:
                heat_delta -= self._cool_rate
            self.temp = round(max(20.0, min(42.0, self.temp + heat_delta)), 2)

            hum_target = base_h - (self.temp - base_t) * 1.6 + 1.5 * math.cos(self._tick_phase)
            hum_delta = (hum_target - self.hum) * 0.22 + self._rng.gauss(0.0, 0.35)
            self.hum = round(max(25.0, min(98.0, self.hum + hum_delta)), 2)

            light_target = base_l + 6.0 * math.sin(self._tick_phase * 0.5)
            light_delta = (light_target - self.light) * 0.3 + self._rng.randint(-2, 2)
            self.light = int(max(0, min(100, round(self.light + light_delta))))

        if self.mode == "AUTO" and self.sensor_ok:
            if self.temp >= self.temp_threshold:
                self.fan_state = True
            elif self.temp <= self.temp_hysteresis:
                self.fan_state = False

        return {
            "room_id": self.room_id,
            "device": self.room_id,
            "seq_id": self.seq_id,
            "edge_ts_ms": int(time.monotonic() * 1000),
            "temp": round(self.temp, 2),
            "hum": round(self.hum, 2),
            "light": int(self.light),
            "heat_index": compute_heat_index_c(self.temp, self.hum),
            "fan_state": bool(self.fan_state),
            "mode": self.mode,
            "sensor_ok": bool(self.sensor_ok),
            "ip": "127.0.0.1 (PySim)",
            "ble_active": False,
            "source": source_label,
            "room_type": "simulator" if source_label == "simulator" else "hardware",
            "temp_threshold": self.temp_threshold,
            "temp_hysteresis": self.temp_hysteresis,
            "light_threshold": self.light_threshold,
            "timestamp": int(time.time() * 1000),
        }


class DeviceBridge:
    """Two-way bridge between PC Gateway, Real ESP32-S3 (Serial + BLE T03), and Python Rooms."""

    def __init__(
        self,
        use_mock: bool = settings.USE_MOCK_DEVICE,
        port: str = settings.SERIAL_PORT,
        baudrate: int = settings.SERIAL_BAUD_RATE,
        channel_mode: str = settings.GATEWAY_CHANNEL_MODE,
        on_telemetry: Optional[Callable[[Dict[str, Any]], None]] = None,
    ):
        self.use_mock = use_mock
        self.port = port
        self.baudrate = baudrate
        self.channel_mode = channel_mode
        self.on_telemetry = on_telemetry

        self._lock = threading.RLock()
        self._running = False
        self._serial_conn: Optional[serial.Serial] = None

        # Pending ACK tracker for Serial latency measurement
        self._pending_acks: Dict[str, Tuple[threading.Event, Dict[str, Any]]] = {}

        # Primary Room Hardware / Failover state
        self._primary_last_serial_ts = 0.0
        self._primary_last_ble_ts = 0.0
        self._primary_last_ble_emit_ts = 0.0
        self._primary_ble_rssi: Optional[int] = None
        self._primary_ble_payload: Optional[Dict[str, Any]] = None
        self._primary_ble_address: Optional[str] = None
        self._ble_tracker = BleLinkTracker()
        self._primary_hardware_online = False

        # Fallback mock runner used ONLY when primary room allows mock fallback (dev mode)
        self._primary_mock_runner = SimulatedRoomRunner(
            {
                "room_id": PRIMARY_ROOM_ID,
                "profile": "hardware_node",
                "temp_threshold": settings.TEMP_HIGH_THRESHOLD,
                "temp_hysteresis": settings.TEMP_HYSTERESIS,
                "light_threshold": settings.LIGHT_LOW_THRESHOLD,
            }
        )

        # Dynamic Python-simulated rooms (Room_2..N)
        self._sim_runners: Dict[str, SimulatedRoomRunner] = {}
        self._latest_by_room: Dict[str, Dict[str, Any]] = {}

    def start(self) -> None:
        if self._running:
            return
        self._running = True

        # Always start hardware readers if enabled or whenever real ESP32-S3 is attached;
        # when use_mock=True, hardware readers are attempted first only if port exists OR
        # fallback simulator keeps primary active during PC-only runs.
        logger.info(
            "Starting DeviceBridge (primary=%s, allow_mock_fallback=%s, channel_mode=%s)",
            PRIMARY_ROOM_ID,
            self.use_mock,
            self.channel_mode,
        )
        threading.Thread(target=self._primary_hardware_supervisor, daemon=True).start()
        if not self.use_mock or os.path.exists(self.port):
            if self.channel_mode != "ble_only":
                threading.Thread(target=self._serial_loop, daemon=True).start()
            if settings.ENABLE_BLE_SCANNER and self.channel_mode != "serial_only":
                threading.Thread(target=self._ble_thread_entry, daemon=True).start()

        threading.Thread(target=self._simulator_loop, daemon=True).start()

    def stop(self) -> None:
        self._running = False
        with self._lock:
            if self._serial_conn and self._serial_conn.is_open:
                try:
                    self._serial_conn.close()
                except Exception:
                    pass
                self._serial_conn = None
        logger.info("Stopped DeviceBridge.")

    def sync_rooms(self, rooms: List[Dict[str, Any]]) -> None:
        """Synchronize Python simulated rooms with SQLite room registry."""
        desired_sims = {
            r["room_id"]: r
            for r in rooms
            if r.get("enabled", True) and not r.get("is_primary") and r.get("backend_type") == "simulator"
        }
        primary_cfg = next((r for r in rooms if r.get("is_primary")), None)

        with self._lock:
            if primary_cfg:
                self.channel_mode = primary_cfg.get("channel_mode", self.channel_mode)
                self._primary_mock_runner.update_config(primary_cfg)

            for rid in list(self._sim_runners.keys()):
                if rid not in desired_sims:
                    del self._sim_runners[rid]
                    self._latest_by_room.pop(rid, None)
                    logger.info("Removed simulator for room '%s'", rid)

            for idx, (rid, cfg) in enumerate(desired_sims.items(), start=1):
                if rid in self._sim_runners:
                    self._sim_runners[rid].update_config(cfg)
                else:
                    self._sim_runners[rid] = SimulatedRoomRunner(cfg, seed_offset=idx * 17)
                    logger.info("Spawned Python simulator for room '%s' (profile=%s)", rid, cfg.get("profile"))

    def get_latest_telemetry(self, room_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        target = room_id or PRIMARY_ROOM_ID
        with self._lock:
            pkt = self._latest_by_room.get(target)
            return dict(pkt) if pkt else None

    def get_all_latest_telemetry(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            return {rid: dict(pkt) for rid, pkt in self._latest_by_room.items()}

    def is_primary_hardware_online(self) -> bool:
        now = time.time()
        with self._lock:
            serial_fresh = (now - self._primary_last_serial_ts) < settings.EDGE_OFFLINE_TIMEOUT_SEC
            ble_fresh = (now - self._primary_last_ble_ts) < settings.EDGE_OFFLINE_TIMEOUT_SEC
            return serial_fresh or ble_fresh

    def send_command(self, cmd_dict: Dict[str, Any], room_id: Optional[str] = None) -> bool:
        """Backward-compatible boolean command wrapper."""
        method = str(cmd_dict.get("method") or cmd_dict.get("cmd") or "")
        params = cmd_dict.get("params") if "params" in cmd_dict else cmd_dict.get("value")
        ok, _, _ = self.dispatch_command(room_id=room_id or PRIMARY_ROOM_ID, method=method, params=params)
        return ok

    def dispatch_command(
        self,
        room_id: str,
        method: str,
        params: Any,
        cmd_id: Optional[str] = None,
    ) -> Tuple[bool, float, str]:
        """Dispatch command to either ESP32-S3 hardware (Serial) or a Python room simulator."""
        t0 = time.perf_counter()
        target = room_id or PRIMARY_ROOM_ID

        if method not in ("setFan", "setStateFAN", "setValue", "setMode", "setThreshold", "simInject", "simReset", "ping"):
            return False, 0.0, f"Rejected unknown method '{method}'"

        norm_method = "setFan" if method in ("setStateFAN", "setValue") else method

        with self._lock:
            sim_runner = self._sim_runners.get(target)

        # Case 1: Simulated Room (Room_2..N)
        if sim_runner is not None:
            with self._lock:
                ok, detail = sim_runner.apply_command(norm_method, params)
            lat = round((time.perf_counter() - t0) * 1000.0, 2)
            return ok, lat, detail

        # Case 2: Primary Hardware Room
        if target != PRIMARY_ROOM_ID:
            return False, 0.0, f"Room '{target}' not registered in DeviceBridge"

        serial_open = False
        with self._lock:
            serial_open = bool(self._serial_conn and self._serial_conn.is_open)

        if serial_open:
            cid = cmd_id or f"cmd-{int(time.time() * 1000) % 1000000}"
            ack_evt = threading.Event()
            ack_holder: Dict[str, Any] = {}
            with self._lock:
                self._pending_acks[cid] = (ack_evt, ack_holder)
                payload = json.dumps({"cmd_id": cid, "method": norm_method, "params": params}) + "\n"
                try:
                    self._serial_conn.write(payload.encode("utf-8"))
                    self._serial_conn.flush()
                except Exception as exc:
                    self._pending_acks.pop(cid, None)
                    return False, round((time.perf_counter() - t0) * 1000.0, 2), f"Serial TX error: {exc}"

            acked = ack_evt.wait(timeout=1.5)
            with self._lock:
                self._pending_acks.pop(cid, None)
            lat = round((time.perf_counter() - t0) * 1000.0, 2)
            if acked and ack_holder.get("status") == "ok":
                return True, lat, f"ESP32-S3 Serial ACK ({norm_method})"
            if acked:
                return False, lat, f"ESP32-S3 rejected command: {ack_holder.get('error', 'error')}"
            return True, lat, f"Serial TX sent ({norm_method}, no immediate ACK)"

        # Case 3: PC Dev fallback for Primary Room only if USE_MOCK_DEVICE=true
        if self.use_mock:
            with self._lock:
                ok, detail = self._primary_mock_runner.apply_command(norm_method, params)
            lat = round((time.perf_counter() - t0) * 1000.0, 2)
            return ok, lat, f"[Mock Fallback] {detail}"

        return False, round((time.perf_counter() - t0) * 1000.0, 2), "ESP32-S3 Serial port disconnected"

    def trigger_mock_anomaly(self, ticks: int = 5, room_id: Optional[str] = None, scenario: str = "heat_spike") -> bool:
        target = room_id or PRIMARY_ROOM_ID
        with self._lock:
            if target == PRIMARY_ROOM_ID:
                self._primary_mock_runner.trigger_scenario(scenario, ticks=ticks)
                return True
            if target in self._sim_runners:
                self._sim_runners[target].trigger_scenario(scenario, ticks=ticks)
                return True
        return False

    def _normalize_hardware_payload(self, raw: Dict[str, Any], source: str) -> Optional[Dict[str, Any]]:
        required = ("temp", "hum")
        if not all(k in raw for k in required):
            return None

        now = time.time()
        with self._lock:
            ble_recent = (now - self._primary_last_ble_ts) < settings.BLE_TIMEOUT_SEC
            rssi = raw.get("rssi_dbm")
            if rssi is None and ble_recent:
                rssi = self._primary_ble_rssi
            seq_id = int(raw.get("seq_id", 0))
            pkt_loss = self._ble_tracker.packet_loss_pct if source == "ble" else 0.0

        temp_val = round(float(raw["temp"]), 2)
        hum_val = round(float(raw["hum"]), 2)
        return {
            "room_id": PRIMARY_ROOM_ID,
            "device": str(raw.get("device", PRIMARY_ROOM_ID)),
            "seq_id": seq_id,
            "edge_ts_ms": int(raw.get("edge_ts_ms", 0)),
            "temp": temp_val,
            "hum": hum_val,
            "light": int(raw.get("light", 50)),
            "heat_index": float(raw.get("heat_index") or compute_heat_index_c(temp_val, hum_val)),
            "fan_state": bool(raw.get("fan_state", False)),
            "mode": str(raw.get("mode", "AUTO")),
            "sensor_ok": bool(raw.get("sensor_ok", True)),
            "ip": str(raw.get("ip", "0.0.0.0")),
            "ble_active": bool(raw.get("ble_active", ble_recent)),
            "rssi_dbm": rssi,
            "packet_loss_pct": pkt_loss,
            "source": source,
            "room_type": "hardware",
            "temp_threshold": float(raw.get("temp_threshold", settings.TEMP_HIGH_THRESHOLD)),
            "temp_hysteresis": float(raw.get("temp_hysteresis", settings.TEMP_HYSTERESIS)),
            "light_threshold": int(raw.get("light_threshold", settings.LIGHT_LOW_THRESHOLD)),
            "timestamp": int(now * 1000),
        }

    def _publish_telemetry(self, normalized: Dict[str, Any]) -> None:
        rid = normalized.get("room_id") or normalized.get("device") or PRIMARY_ROOM_ID
        with self._lock:
            self._latest_by_room[rid] = normalized
        if self.on_telemetry:
            try:
                self.on_telemetry(normalized)
            except Exception as exc:
                logger.error("Error in on_telemetry callback for %s: %s", rid, exc)

    # ==========================================
    # SIMULATED ROOMS + PRIMARY MOCK FALLBACK LOOP
    # ==========================================
    def _simulator_loop(self) -> None:
        while self._running:
            with self._lock:
                runners = list(self._sim_runners.values())
                hw_online = self.is_primary_hardware_online()
                run_primary_mock = self.use_mock and not hw_online

            if run_primary_mock:
                pkt = self._primary_mock_runner.step(source_label="mock_fallback")
                pkt["ble_active"] = True
                pkt["rssi_dbm"] = -54
                pkt["packet_loss_pct"] = 0.0
                self._publish_telemetry(pkt)

            for runner in runners:
                pkt = runner.step(source_label="simulator")
                self._publish_telemetry(pkt)

            time.sleep(settings.TELEMETRY_INTERVAL_SEC)

    def _primary_hardware_supervisor(self) -> None:
        """Promote BLE Advertising/GATT payload whenever Serial is absent or channel_mode=='ble_only'."""
        while self._running:
            now = time.time()
            with self._lock:
                serial_fresh = (now - self._primary_last_serial_ts) < 3.8
                ble_fresh = (now - self._primary_last_ble_ts) < settings.BLE_TIMEOUT_SEC
                ble_pkt = dict(self._primary_ble_payload) if self._primary_ble_payload else None
                can_emit_ble = (
                    ble_fresh
                    and ble_pkt is not None
                    and (self.channel_mode == "ble_only" or (self.channel_mode == "auto_failover" and not serial_fresh))
                    and (now - self._primary_last_ble_emit_ts >= settings.TELEMETRY_INTERVAL_SEC - 0.15)
                )

            if can_emit_ble and ble_pkt is not None:
                norm = self._normalize_hardware_payload(ble_pkt, source="ble")
                if norm:
                    with self._lock:
                        self._primary_last_ble_emit_ts = now
                    self._publish_telemetry(norm)

            time.sleep(0.5)

    # ==========================================
    # REAL HARDWARE SERIAL LOOP (ESP32-S3)
    # ==========================================
    def _serial_loop(self) -> None:
        while self._running:
            if not self._serial_conn or not self._serial_conn.is_open:
                try:
                    self._serial_conn = serial.Serial(self.port, self.baudrate, timeout=1.0)
                    logger.info("Connected to ESP32-S3 Serial port %s @ %d", self.port, self.baudrate)
                except Exception as exc:
                    logger.debug("Serial port %s unavailable (%s); retrying in 3s", self.port, exc)
                    time.sleep(3.0)
                    continue

            try:
                raw_bytes = self._serial_conn.readline()
                line = raw_bytes.decode("utf-8", errors="ignore").strip()
                if not line or not line.startswith("{"):
                    continue
                msg = json.loads(line)

                if msg.get("type") == "ack":
                    cid = str(msg.get("cmd_id", ""))
                    with self._lock:
                        pending = self._pending_acks.get(cid)
                        if pending:
                            evt, holder = pending
                            holder.update(msg)
                            evt.set()
                    continue

                with self._lock:
                    self._primary_last_serial_ts = time.time()
                    if self.channel_mode == "ble_only":
                        # Ble-only diagnostic test mode skips serial telemetry emission
                        continue

                normalized = self._normalize_hardware_payload(msg, source="serial")
                if normalized:
                    self._publish_telemetry(normalized)
            except json.JSONDecodeError:
                logger.debug("Ignored malformed Serial JSON line.")
            except Exception as exc:
                logger.warning("Serial connection lost (%s); reconnecting...", exc)
                with self._lock:
                    if self._serial_conn:
                        try:
                            self._serial_conn.close()
                        except Exception:
                            pass
                        self._serial_conn = None
                time.sleep(2.0)

    # ==========================================
    # REAL HARDWARE BLE SCANNER + GATT READER (T03)
    # ==========================================
    def _ble_thread_entry(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._ble_scan_loop())
        finally:
            loop.close()

    async def _ble_scan_loop(self) -> None:
        while self._running:
            matched_address: Optional[str] = None
            got_adv_payload = False
            try:
                devices = await BleakScanner.discover(timeout=3.0, return_adv=True)
                for _, (device, adv_data) in devices.items():
                    name = device.name or adv_data.local_name or ""
                    uuids = [u.lower() for u in (adv_data.service_uuids or [])]
                    if name != settings.BLE_DEVICE_NAME and settings.BLE_SERVICE_UUID.lower() not in uuids:
                        continue

                    matched_address = device.address
                    with self._lock:
                        self._primary_last_ble_ts = time.time()
                        self._primary_ble_rssi = adv_data.rssi
                        self._primary_ble_address = device.address

                    for _, payload_bytes in (adv_data.service_data or {}).items():
                        parsed = parse_ble_payload(payload_bytes.decode("utf-8", errors="ignore"))
                        if parsed:
                            with self._lock:
                                self._ble_tracker.observe(int(parsed.get("seq_id", 0)))
                                self._primary_ble_payload = parsed
                            got_adv_payload = True
                            break

                # Connect via active GATT Notify when in ble_only mode or Serial failover
                serial_stale = (time.time() - self._primary_last_serial_ts) >= 3.8
                if matched_address and (self.channel_mode == "ble_only" or serial_stale):
                    await self._stream_gatt_notifications(matched_address)
                elif matched_address and not got_adv_payload:
                    await self._read_gatt_characteristic(matched_address)

            except Exception as exc:
                logger.warning("[BLE T03] BLE scan warning: %s", exc)
            await asyncio.sleep(1.5)

    def _ingest_ble_bytes(self, raw_bytes: bytearray | bytes) -> None:
        parsed = parse_ble_payload(bytes(raw_bytes).decode("utf-8", errors="ignore"))
        if parsed:
            with self._lock:
                self._primary_last_ble_ts = time.time()
                if parsed.get("rssi_dbm") is not None:
                    self._primary_ble_rssi = int(parsed["rssi_dbm"])
                self._ble_tracker.observe(int(parsed.get("seq_id", 0)))
                self._primary_ble_payload = parsed

    async def _stream_gatt_notifications(self, address: str) -> None:
        """Maintain an active BLE GATT connection & subscribe to live Characteristic Notify (T03)."""
        try:
            async with BleakClient(address, timeout=6.0) as client:
                logger.info("[BLE T03] Connected via GATT to %s (%s)", settings.BLE_DEVICE_NAME, address)
                try:
                    initial_bytes = await client.read_gatt_char(settings.BLE_CHARACTERISTIC_UUID)
                    self._ingest_ble_bytes(initial_bytes)
                except Exception:
                    pass

                def _on_notify(_sender: Any, data: bytearray) -> None:
                    self._ingest_ble_bytes(data)

                await client.start_notify(settings.BLE_CHARACTERISTIC_UUID, _on_notify)
                last_poll = time.time()
                while self._running and client.is_connected:
                    if self.channel_mode == "serial_only":
                        break
                    serial_fresh = (time.time() - self._primary_last_serial_ts) < 3.8
                    if self.channel_mode == "auto_failover" and serial_fresh:
                        break
                    # Fallback active GATT read if notify has been quiet > 2.8s
                    with self._lock:
                        notify_age = time.time() - self._primary_last_ble_ts
                    if notify_age >= 2.8 and (time.time() - last_poll) >= 2.0:
                        last_poll = time.time()
                        try:
                            polled = await client.read_gatt_char(settings.BLE_CHARACTERISTIC_UUID)
                            self._ingest_ble_bytes(polled)
                        except Exception:
                            break
                    await asyncio.sleep(0.5)
        except Exception as exc:
            logger.warning("[BLE T03] GATT connection ended (%s); re-scanning...", exc)

    async def _read_gatt_characteristic(self, address: str) -> None:
        try:
            async with BleakClient(address, timeout=4.0) as client:
                raw_bytes = await client.read_gatt_char(settings.BLE_CHARACTERISTIC_UUID)
                self._ingest_ble_bytes(raw_bytes)
        except Exception as exc:
            logger.debug("GATT read fallback error: %s", exc)


import os  # noqa: E402
