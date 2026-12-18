"""Thread-safe & multi-process WAL SQLite storage manager for SmartRoom IoT Gateway.

Provides persistent persistence across 6 tables defined in the v2.0 Data Contract:
- rooms: Registry of the primary hardware ESP32-S3 room + Python-simulated rooms
- telemetry_history: Per-room time-series readings, link quality, and AI outcomes
- offline_outbox: FIFO Store-and-Forward queue for CoreIOT MQTT disconnect recovery
- event_logs: N06 event detection & acknowledgement history with CSV export
- command_audit: End-to-end audit log of RPC/UI/button control commands & latencies
- ui_commands: Reliable command queue between Web Local UI and Gateway orchestrator
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import sqlite3
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from gateway.config import settings

PRIMARY_ROOM_ID = settings.CHILD_DEVICE_NAME
_ROOM_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,31}$")

VALID_PROFILES = (
    "hardware_node",
    "living_room",
    "bedroom",
    "study_room",
    "server_closet",
    "lab_room",
)

VALID_SCENARIOS = (
    "normal",
    "heat_spike",
    "over_temp",
    "low_light",
    "sensor_fault",
    "humid_spike",
)


def validate_room_id(room_id: str) -> str:
    """Validate and normalize a room/device identifier."""
    cleaned = (room_id or "").strip()
    if not _ROOM_ID_PATTERN.match(cleaned):
        raise ValueError(
            "Invalid room_id: must start with alphanumeric character and contain only "
            "letters, digits, '_' or '-' (length 2..32)."
        )
    return cleaned


class DatabaseManager:
    """SQLite persistence layer shared safely across threads and Gateway/Web processes."""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or settings.DB_PATH
        parent = os.path.dirname(os.path.abspath(self.db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)

        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            self.db_path,
            timeout=10.0,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        self._configure_connection()
        self.init_db()

    def _configure_connection(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.execute("PRAGMA foreign_keys=ON;")

    def init_db(self) -> None:
        """Create schema idempotently and ensure the primary hardware room exists."""
        with self._lock, self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS rooms (
                    room_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    is_primary INTEGER NOT NULL DEFAULT 0,
                    backend_type TEXT NOT NULL CHECK (backend_type IN ('hardware', 'simulator')),
                    channel_mode TEXT NOT NULL DEFAULT 'auto_failover',
                    profile TEXT NOT NULL DEFAULT 'living_room',
                    temp_threshold REAL NOT NULL DEFAULT 30.0,
                    temp_hysteresis REAL NOT NULL DEFAULT 29.0,
                    light_threshold INTEGER NOT NULL DEFAULT 30,
                    sim_scenario TEXT NOT NULL DEFAULT 'normal',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS telemetry_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    room_id TEXT NOT NULL,
                    seq_id INTEGER NOT NULL DEFAULT 0,
                    ts_epoch REAL NOT NULL,
                    edge_ts_ms INTEGER NOT NULL DEFAULT 0,
                    temp REAL NOT NULL,
                    hum REAL NOT NULL,
                    light INTEGER NOT NULL,
                    heat_index REAL NOT NULL DEFAULT 0.0,
                    fan_state INTEGER NOT NULL DEFAULT 0,
                    mode TEXT NOT NULL DEFAULT 'AUTO',
                    source TEXT NOT NULL DEFAULT 'unknown',
                    rssi_dbm INTEGER,
                    packet_loss_pct REAL NOT NULL DEFAULT 0.0,
                    sensor_ok INTEGER NOT NULL DEFAULT 1,
                    ai_status TEXT NOT NULL DEFAULT 'Normal',
                    ai_score REAL NOT NULL DEFAULT 0.0,
                    ai_reason TEXT NOT NULL DEFAULT 'Normal baseline',
                    gateway_latency_ms REAL NOT NULL DEFAULT 0.0,
                    FOREIGN KEY (room_id) REFERENCES rooms(room_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_telemetry_room_ts
                    ON telemetry_history(room_id, ts_epoch DESC, id DESC);

                CREATE TABLE IF NOT EXISTS offline_outbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    room_id TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    ts_ms INTEGER NOT NULL,
                    created_at REAL NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_outbox_id ON offline_outbox(id ASC);

                CREATE TABLE IF NOT EXISTS event_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    room_id TEXT NOT NULL,
                    ts_epoch REAL NOT NULL,
                    category TEXT NOT NULL,
                    severity TEXT NOT NULL CHECK (severity IN ('INFO', 'WARNING', 'MAJOR', 'CRITICAL')),
                    message TEXT NOT NULL,
                    details_json TEXT NOT NULL DEFAULT '{}',
                    acknowledged INTEGER NOT NULL DEFAULT 0,
                    acknowledged_at REAL,
                    ack_note TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_events_room_ts
                    ON event_logs(room_id, ts_epoch DESC, id DESC);
                CREATE INDEX IF NOT EXISTS idx_events_ack
                    ON event_logs(acknowledged, severity);

                CREATE TABLE IF NOT EXISTS command_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cmd_id TEXT NOT NULL,
                    room_id TEXT NOT NULL,
                    origin TEXT NOT NULL,
                    method TEXT NOT NULL,
                    params_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('queued', 'dispatched', 'acked', 'failed')),
                    latency_ms REAL,
                    created_at REAL NOT NULL,
                    completed_at REAL,
                    detail TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_cmd_audit_room_ts
                    ON command_audit(room_id, created_at DESC, id DESC);

                CREATE TABLE IF NOT EXISTS ui_commands (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    room_id TEXT NOT NULL,
                    method TEXT NOT NULL,
                    params_json TEXT NOT NULL,
                    origin TEXT NOT NULL DEFAULT 'local_web',
                    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'failed')),
                    created_at REAL NOT NULL,
                    processed_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_ui_commands_status
                    ON ui_commands(status, id ASC);
                """
            )
            self._conn.execute(
                """
                INSERT INTO rooms (
                    room_id, display_name, is_primary, backend_type, channel_mode,
                    profile, temp_threshold, temp_hysteresis, light_threshold,
                    sim_scenario, enabled, created_at
                ) VALUES (?, ?, 1, 'hardware', ?, 'hardware_node', ?, ?, ?, 'normal', 1, ?)
                ON CONFLICT(room_id) DO UPDATE SET
                    is_primary = 1,
                    backend_type = 'hardware',
                    channel_mode = excluded.channel_mode;
                """,
                (
                    PRIMARY_ROOM_ID,
                    settings.PRIMARY_ROOM_DISPLAY_NAME,
                    settings.GATEWAY_CHANNEL_MODE,
                    settings.TEMP_HIGH_THRESHOLD,
                    settings.TEMP_HYSTERESIS,
                    settings.LIGHT_LOW_THRESHOLD,
                    time.time(),
                ),
            )

    def close(self) -> None:
        """Close underlying SQLite connection cleanly."""
        with self._lock:
            self._conn.close()

    # ==========================================
    # 1. ROOM REGISTRY (Hardware Primary + Python Simulators)
    # ==========================================

    @staticmethod
    def _row_to_room(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "room_id": row["room_id"],
            "display_name": row["display_name"],
            "is_primary": bool(row["is_primary"]),
            "backend_type": row["backend_type"],
            "channel_mode": row["channel_mode"],
            "profile": row["profile"],
            "temp_threshold": float(row["temp_threshold"]),
            "temp_hysteresis": float(row["temp_hysteresis"]),
            "light_threshold": int(row["light_threshold"]),
            "sim_scenario": row["sim_scenario"],
            "enabled": bool(row["enabled"]),
            "created_at": float(row["created_at"]),
        }

    def list_rooms(self, enabled_only: bool = False) -> List[Dict[str, Any]]:
        """List registered rooms, always keeping the primary ESP32-S3 room first."""
        sql = "SELECT * FROM rooms"
        params: Tuple[Any, ...] = ()
        if enabled_only:
            sql += " WHERE enabled = 1"
        sql += " ORDER BY is_primary DESC, created_at ASC"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_room(r) for r in rows]

    def get_room(self, room_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM rooms WHERE room_id = ?", (room_id,)
            ).fetchone()
        return self._row_to_room(row) if row else None

    def create_simulated_room(
        self,
        room_id: str,
        display_name: str,
        profile: str = "living_room",
        temp_threshold: float = settings.TEMP_HIGH_THRESHOLD,
        temp_hysteresis: float = settings.TEMP_HYSTERESIS,
        light_threshold: int = settings.LIGHT_LOW_THRESHOLD,
        sim_scenario: str = "normal",
    ) -> Dict[str, Any]:
        """Register a new Python-simulated room; rejects duplicate IDs or invalid params."""
        norm_id = validate_room_id(room_id)
        if norm_id == PRIMARY_ROOM_ID:
            raise ValueError(f"Room ID '{PRIMARY_ROOM_ID}' is reserved for the primary ESP32-S3 hardware room.")
        clean_name = (display_name or "").strip() or norm_id
        if profile not in VALID_PROFILES or profile == "hardware_node":
            profile = "living_room"
        if sim_scenario not in VALID_SCENARIOS:
            sim_scenario = "normal"
        if temp_hysteresis > temp_threshold:
            raise ValueError("temp_hysteresis cannot exceed temp_threshold.")

        now = time.time()
        with self._lock, self._conn:
            existing = self._conn.execute(
                "SELECT 1 FROM rooms WHERE room_id = ?", (norm_id,)
            ).fetchone()
            if existing:
                raise ValueError(f"Room '{norm_id}' already exists.")

            self._conn.execute(
                """
                INSERT INTO rooms (
                    room_id, display_name, is_primary, backend_type, channel_mode,
                    profile, temp_threshold, temp_hysteresis, light_threshold,
                    sim_scenario, enabled, created_at
                ) VALUES (?, ?, 0, 'simulator', 'python_sim', ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    norm_id,
                    clean_name,
                    profile,
                    float(temp_threshold),
                    float(temp_hysteresis),
                    int(light_threshold),
                    sim_scenario,
                    now,
                ),
            )
            self._insert_event_locked(
                room_id=norm_id,
                category="ROOM_ADDED",
                severity="INFO",
                message=f"Added Python-simulated room '{clean_name}' ({norm_id}, profile={profile}).",
                details={"profile": profile, "backend_type": "simulator"},
                ts_epoch=now,
            )
        created = self.get_room(norm_id)
        assert created is not None
        return created

    def update_room_config(
        self,
        room_id: str,
        display_name: Optional[str] = None,
        channel_mode: Optional[str] = None,
        profile: Optional[str] = None,
        temp_threshold: Optional[float] = None,
        temp_hysteresis: Optional[float] = None,
        light_threshold: Optional[int] = None,
        sim_scenario: Optional[str] = None,
        enabled: Optional[bool] = None,
    ) -> Optional[Dict[str, Any]]:
        """Update room thresholds, scenario, or channel preferences safely."""
        current = self.get_room(room_id)
        if not current:
            return None

        new_temp_high = float(temp_threshold) if temp_threshold is not None else current["temp_threshold"]
        new_temp_hyst = float(temp_hysteresis) if temp_hysteresis is not None else current["temp_hysteresis"]
        if new_temp_hyst > new_temp_high:
            raise ValueError("temp_hysteresis cannot exceed temp_threshold.")

        new_light = int(light_threshold) if light_threshold is not None else current["light_threshold"]
        new_name = (display_name or "").strip() if display_name is not None else current["display_name"]
        new_channel = channel_mode if channel_mode is not None else current["channel_mode"]
        new_profile = profile if (profile in VALID_PROFILES and not current["is_primary"]) else current["profile"]
        new_scenario = sim_scenario if (sim_scenario in VALID_SCENARIOS and not current["is_primary"]) else current["sim_scenario"]
        new_enabled = current["enabled"] if current["is_primary"] else (bool(enabled) if enabled is not None else current["enabled"])

        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE rooms SET
                    display_name = ?,
                    channel_mode = ?,
                    profile = ?,
                    temp_threshold = ?,
                    temp_hysteresis = ?,
                    light_threshold = ?,
                    sim_scenario = ?,
                    enabled = ?
                WHERE room_id = ?
                """,
                (
                    new_name,
                    new_channel,
                    new_profile,
                    new_temp_high,
                    new_temp_hyst,
                    new_light,
                    new_scenario,
                    1 if new_enabled else 0,
                    room_id,
                ),
            )
        return self.get_room(room_id)

    def delete_room(self, room_id: str) -> bool:
        """Delete a Python-simulated room; protects the primary ESP32-S3 hardware room."""
        room = self.get_room(room_id)
        if not room:
            return False
        if room["is_primary"] or room["backend_type"] == "hardware":
            raise ValueError("Cannot delete the primary ESP32-S3 hardware room.")

        with self._lock, self._conn:
            self._conn.execute("DELETE FROM rooms WHERE room_id = ?", (room_id,))
            self._insert_event_locked(
                room_id=room_id,
                category="ROOM_REMOVED",
                severity="INFO",
                message=f"Removed Python-simulated room '{room['display_name']}' ({room_id}).",
                details={"display_name": room["display_name"]},
            )
        return True

    # ==========================================
    # 2. TELEMETRY HISTORY
    # ==========================================

    def insert_telemetry(
        self,
        room_id: str,
        temp: float,
        hum: float,
        light: int,
        fan_state: bool,
        mode: str,
        source: str,
        ai_status: str = "Normal",
        ai_score: float = 0.0,
        ai_reason: str = "Normal baseline",
        seq_id: int = 0,
        edge_ts_ms: int = 0,
        heat_index: float = 0.0,
        rssi_dbm: Optional[int] = None,
        packet_loss_pct: float = 0.0,
        sensor_ok: bool = True,
        gateway_latency_ms: float = 0.0,
        ts_epoch: Optional[float] = None,
    ) -> int:
        ts_val = float(ts_epoch if ts_epoch is not None else time.time())
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO telemetry_history (
                    room_id, seq_id, ts_epoch, edge_ts_ms, temp, hum, light,
                    heat_index, fan_state, mode, source, rssi_dbm, packet_loss_pct,
                    sensor_ok, ai_status, ai_score, ai_reason, gateway_latency_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    room_id,
                    int(seq_id),
                    ts_val,
                    int(edge_ts_ms),
                    float(temp),
                    float(hum),
                    int(light),
                    float(heat_index),
                    1 if fan_state else 0,
                    str(mode),
                    str(source),
                    int(rssi_dbm) if rssi_dbm is not None else None,
                    float(packet_loss_pct),
                    1 if sensor_ok else 0,
                    str(ai_status),
                    float(ai_score),
                    str(ai_reason),
                    float(gateway_latency_ms),
                ),
            )
            return int(cur.lastrowid)

    def get_telemetry_history(
        self,
        room_id: Optional[str] = None,
        limit: int = 120,
        since_ts: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """Return telemetry ordered chronologically (oldest -> newest) for charts."""
        clauses: List[str] = []
        params: List[Any] = []
        if room_id:
            clauses.append("room_id = ?")
            params.append(room_id)
        if since_ts is not None:
            clauses.append("ts_epoch >= ?")
            params.append(float(since_ts))
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"""
            SELECT * FROM (
                SELECT * FROM telemetry_history
                {where}
                ORDER BY ts_epoch DESC, id DESC
                LIMIT ?
            ) sub
            ORDER BY ts_epoch ASC, id ASC
        """
        params.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [
            {
                "id": row["id"],
                "room_id": row["room_id"],
                "seq_id": row["seq_id"],
                "ts_epoch": float(row["ts_epoch"]),
                "edge_ts_ms": int(row["edge_ts_ms"]),
                "temp": float(row["temp"]),
                "hum": float(row["hum"]),
                "light": int(row["light"]),
                "heat_index": float(row["heat_index"]),
                "fan_state": bool(row["fan_state"]),
                "mode": row["mode"],
                "source": row["source"],
                "rssi_dbm": row["rssi_dbm"],
                "packet_loss_pct": float(row["packet_loss_pct"]),
                "sensor_ok": bool(row["sensor_ok"]),
                "ai_status": row["ai_status"],
                "ai_score": float(row["ai_score"]),
                "ai_reason": row["ai_reason"],
                "gateway_latency_ms": float(row["gateway_latency_ms"]),
            }
            for row in rows
        ]

    # ==========================================
    # 3. OFFLINE OUTBOX (Store-and-Forward T08/T15)
    # ==========================================

    def enqueue_outbox(
        self,
        room_id: str,
        topic: str,
        payload_dict: Dict[str, Any],
        ts_ms: Optional[int] = None,
        max_outbox_size: int = 5000,
    ) -> int:
        ts_ms_val = int(ts_ms if ts_ms is not None else time.time() * 1000)
        now = time.time()
        payload_json = json.dumps(payload_dict, ensure_ascii=False)
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO offline_outbox (room_id, topic, payload_json, ts_ms, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (room_id, topic, payload_json, ts_ms_val, now),
            )
            # Enforce bounded FIFO buffer to avoid unbounded disk growth on long outages
            self._conn.execute(
                """
                DELETE FROM offline_outbox
                WHERE id IN (
                    SELECT id FROM offline_outbox
                    ORDER BY id DESC
                    LIMIT -1 OFFSET ?
                )
                """,
                (int(max_outbox_size),),
            )
            return int(cur.lastrowid)

    def peek_outbox(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM offline_outbox ORDER BY id ASC LIMIT ?", (int(limit),)
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "room_id": r["room_id"],
                "topic": r["topic"],
                "payload": json.loads(r["payload_json"]),
                "ts_ms": int(r["ts_ms"]),
                "created_at": float(r["created_at"]),
                "attempts": int(r["attempts"]),
                "last_error": r["last_error"] or "",
            }
            for r in rows
        ]

    def delete_outbox_ids(self, row_ids: Iterable[int]) -> int:
        ids = [int(i) for i in row_ids]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self._lock, self._conn:
            cur = self._conn.execute(
                f"DELETE FROM offline_outbox WHERE id IN ({placeholders})", tuple(ids)
            )
            return int(cur.rowcount)

    def mark_outbox_failed(self, row_id: int, error_msg: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE offline_outbox SET attempts = attempts + 1, last_error = ? WHERE id = ?",
                (str(error_msg)[:250], int(row_id)),
            )

    def count_outbox(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM offline_outbox").fetchone()
        return int(row["cnt"]) if row else 0

    # ==========================================
    # 4. EVENT LOGS (N06 Detect & Record Events)
    # ==========================================

    def _insert_event_locked(
        self,
        room_id: str,
        category: str,
        severity: str,
        message: str,
        details: Optional[Dict[str, Any]] = None,
        ts_epoch: Optional[float] = None,
    ) -> int:
        sev = severity if severity in ("INFO", "WARNING", "MAJOR", "CRITICAL") else "INFO"
        ts_val = float(ts_epoch if ts_epoch is not None else time.time())
        cur = self._conn.execute(
            """
            INSERT INTO event_logs (room_id, ts_epoch, category, severity, message, details_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                room_id,
                ts_val,
                str(category),
                sev,
                str(message),
                json.dumps(details or {}, ensure_ascii=False),
            ),
        )
        return int(cur.lastrowid)

    def insert_event(
        self,
        room_id: str,
        category: str,
        severity: str,
        message: str,
        details: Optional[Dict[str, Any]] = None,
        ts_epoch: Optional[float] = None,
    ) -> int:
        with self._lock, self._conn:
            return self._insert_event_locked(
                room_id=room_id,
                category=category,
                severity=severity,
                message=message,
                details=details,
                ts_epoch=ts_epoch,
            )

    def list_events(
        self,
        room_id: Optional[str] = None,
        severity: Optional[str] = None,
        category: Optional[str] = None,
        acknowledged: Optional[bool] = None,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if room_id:
            clauses.append("room_id = ?")
            params.append(room_id)
        if severity:
            clauses.append("severity = ?")
            params.append(severity)
        if category:
            clauses.append("category = ?")
            params.append(category)
        if acknowledged is not None:
            clauses.append("acknowledged = ?")
            params.append(1 if acknowledged else 0)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"SELECT * FROM event_logs {where} ORDER BY ts_epoch DESC, id DESC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [
            {
                "id": int(r["id"]),
                "room_id": r["room_id"],
                "ts_epoch": float(r["ts_epoch"]),
                "category": r["category"],
                "severity": r["severity"],
                "message": r["message"],
                "details": json.loads(r["details_json"] or "{}"),
                "acknowledged": bool(r["acknowledged"]),
                "acknowledged_at": float(r["acknowledged_at"]) if r["acknowledged_at"] else None,
                "ack_note": r["ack_note"] or "",
            }
            for r in rows
        ]

    def acknowledge_event(self, event_id: int, note: str = "") -> bool:
        now = time.time()
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                UPDATE event_logs
                SET acknowledged = 1, acknowledged_at = ?, ack_note = ?
                WHERE id = ?
                """,
                (now, str(note or "")[:200], int(event_id)),
            )
            return cur.rowcount > 0

    def acknowledge_all(self, room_id: Optional[str] = None, note: str = "Bulk acknowledged") -> int:
        now = time.time()
        with self._lock, self._conn:
            if room_id:
                cur = self._conn.execute(
                    """
                    UPDATE event_logs
                    SET acknowledged = 1, acknowledged_at = ?, ack_note = ?
                    WHERE acknowledged = 0 AND room_id = ?
                    """,
                    (now, note, room_id),
                )
            else:
                cur = self._conn.execute(
                    """
                    UPDATE event_logs
                    SET acknowledged = 1, acknowledged_at = ?, ack_note = ?
                    WHERE acknowledged = 0
                    """,
                    (now, note),
                )
            return int(cur.rowcount)

    def get_event_stats(self, room_id: Optional[str] = None) -> Dict[str, Any]:
        clauses = ["room_id = ?"] if room_id else []
        params: Tuple[Any, ...] = (room_id,) if room_id else ()
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT severity, acknowledged, COUNT(*) AS cnt
                FROM event_logs {where}
                GROUP BY severity, acknowledged
                """,
                params,
            ).fetchall()
        total = 0
        unacked = 0
        by_severity = {"INFO": 0, "WARNING": 0, "MAJOR": 0, "CRITICAL": 0}
        for r in rows:
            cnt = int(r["cnt"])
            total += cnt
            if not r["acknowledged"]:
                unacked += cnt
            if r["severity"] in by_severity:
                by_severity[r["severity"]] += cnt
        return {"total": total, "unacknowledged": unacked, "by_severity": by_severity}

    def export_events_csv(self, room_id: Optional[str] = None, limit: int = 2000) -> str:
        events = self.list_events(room_id=room_id, limit=limit)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "id",
                "room_id",
                "ts_epoch",
                "category",
                "severity",
                "message",
                "acknowledged",
                "acknowledged_at",
                "ack_note",
            ]
        )
        for ev in events:
            writer.writerow(
                [
                    ev["id"],
                    ev["room_id"],
                    f"{ev['ts_epoch']:.3f}",
                    ev["category"],
                    ev["severity"],
                    ev["message"],
                    int(ev["acknowledged"]),
                    f"{ev['acknowledged_at']:.3f}" if ev["acknowledged_at"] else "",
                    ev["ack_note"],
                ]
            )
        return buf.getvalue()

    # ==========================================
    # 5. COMMAND AUDIT & UI COMMAND QUEUE
    # ==========================================

    def log_command(
        self,
        cmd_id: str,
        room_id: str,
        origin: str,
        method: str,
        params: Any,
        status: str = "queued",
        latency_ms: Optional[float] = None,
        detail: str = "",
    ) -> int:
        now = time.time()
        completed_at = now if status in ("acked", "failed") else None
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO command_audit (
                    cmd_id, room_id, origin, method, params_json, status,
                    latency_ms, created_at, completed_at, detail
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cmd_id,
                    room_id,
                    origin,
                    method,
                    json.dumps(params, ensure_ascii=False),
                    status,
                    float(latency_ms) if latency_ms is not None else None,
                    now,
                    completed_at,
                    str(detail)[:300],
                ),
            )
            return int(cur.lastrowid)

    def update_command_status(
        self,
        cmd_id: str,
        status: str,
        latency_ms: Optional[float] = None,
        detail: str = "",
    ) -> bool:
        now = time.time()
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                UPDATE command_audit
                SET status = ?,
                    latency_ms = COALESCE(?, latency_ms),
                    completed_at = ?,
                    detail = CASE WHEN ? != '' THEN ? ELSE detail END
                WHERE cmd_id = ?
                """,
                (
                    status,
                    float(latency_ms) if latency_ms is not None else None,
                    now,
                    detail,
                    str(detail)[:300],
                    cmd_id,
                ),
            )
            return cur.rowcount > 0

    def list_commands(self, room_id: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        where = "WHERE room_id = ?" if room_id else ""
        params: Tuple[Any, ...] = (room_id, int(limit)) if room_id else (int(limit),)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM command_audit {where} ORDER BY created_at DESC, id DESC LIMIT ?",
                params,
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "cmd_id": r["cmd_id"],
                "room_id": r["room_id"],
                "origin": r["origin"],
                "method": r["method"],
                "params": json.loads(r["params_json"]),
                "status": r["status"],
                "latency_ms": float(r["latency_ms"]) if r["latency_ms"] is not None else None,
                "created_at": float(r["created_at"]),
                "completed_at": float(r["completed_at"]) if r["completed_at"] else None,
                "detail": r["detail"] or "",
            }
            for r in rows
        ]

    def enqueue_ui_command(
        self,
        room_id: str,
        method: str,
        params: Any,
        origin: str = "local_web",
    ) -> int:
        now = time.time()
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO ui_commands (room_id, method, params_json, origin, status, created_at)
                VALUES (?, ?, ?, ?, 'pending', ?)
                """,
                (room_id, method, json.dumps(params, ensure_ascii=False), origin, now),
            )
            return int(cur.lastrowid)

    def fetch_pending_ui_commands(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM ui_commands WHERE status = 'pending' ORDER BY id ASC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "room_id": r["room_id"],
                "method": r["method"],
                "params": json.loads(r["params_json"]),
                "origin": r["origin"],
                "created_at": float(r["created_at"]),
            }
            for r in rows
        ]

    def mark_ui_command(self, cmd_row_id: int, status: str = "done") -> None:
        norm_status = "done" if status == "done" else "failed"
        now = time.time()
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE ui_commands SET status = ?, processed_at = ? WHERE id = ?",
                (norm_status, now, int(cmd_row_id)),
            )
