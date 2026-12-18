"""Real telemetry dataset collector & SQLite exporter for T09 AI training."""

from __future__ import annotations

import argparse
import csv
import os
import time
from typing import Any, Dict, List

import pandas as pd

from gateway.config import settings
from gateway.core.device_bridge import DeviceBridge
from gateway.storage.db_manager import DatabaseManager, PRIMARY_ROOM_ID


def collect_serial_episode(
    duration_sec: int = 30,
    label: int = 1,
    scenario: str = "normal",
    episode_id: str = "",
    output_csv: str = "",
    use_mock: bool = False,
) -> pd.DataFrame:
    """Record live sequential samples from ESP32-S3 Serial/BLE or mock bridge."""
    ep_name = episode_id or f"live_{scenario}_{int(time.time())}"
    rows: List[Dict[str, Any]] = []

    def _on_pkt(pkt: Dict[str, Any]) -> None:
        rows.append(
            {
                "episode_id": ep_name,
                "seq_idx": len(rows),
                "temp": pkt["temp"],
                "hum": pkt["hum"],
                "light": pkt["light"],
                "label": int(label),
                "scenario": scenario,
                "origin": pkt.get("source", "serial"),
            }
        )

    bridge = DeviceBridge(use_mock=use_mock, on_telemetry=_on_pkt)
    bridge.start()
    print(f"[AI DataCollector] Recording '{ep_name}' (label={label}, mock={use_mock}) for {duration_sec}s...")
    try:
        time.sleep(duration_sec)
    finally:
        bridge.stop()

    df = pd.DataFrame(rows)
    if output_csv and not df.empty:
        append_to_dataset(df, output_csv)
    return df


def export_sqlite_episodes(
    db_path: str = settings.DB_PATH,
    room_id: str = PRIMARY_ROOM_ID,
    limit: int = 500,
    default_label: int = 1,
) -> pd.DataFrame:
    """Export persisted SQLite telemetry_history rows into labeled episode format."""
    db = DatabaseManager(db_path=db_path)
    try:
        hist = db.get_telemetry_history(room_id=room_id, limit=limit)
    finally:
        db.close()

    records: List[Dict[str, Any]] = []
    for idx, row in enumerate(hist):
        lbl = -1 if row["ai_status"] == "Anomaly" else default_label
        records.append(
            {
                "episode_id": f"sqlite_{room_id}",
                "seq_idx": idx,
                "temp": row["temp"],
                "hum": row["hum"],
                "light": row["light"],
                "label": lbl,
                "scenario": row["ai_reason"],
                "origin": row["source"],
            }
        )
    return pd.DataFrame(records)


def append_to_dataset(df: pd.DataFrame, csv_path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(csv_path)), exist_ok=True)
    header = not os.path.exists(csv_path)
    df.to_csv(csv_path, mode="a", header=header, index=False, quoting=csv.QUOTE_MINIMAL)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Collect real sensor episodes for T09 AI training")
    parser.add_argument("--duration", type=int, default=30, help="Recording duration in seconds")
    parser.add_argument("--label", type=int, choices=[1, -1], default=1, help="1=Normal, -1=Anomaly")
    parser.add_argument("--scenario", type=str, default="normal", help="Scenario tag")
    parser.add_argument("--output", type=str, default="", help="Optional CSV output file")
    parser.add_argument("--export-sqlite", action="store_true", help="Export existing SQLite history instead of live capture")
    parser.add_argument("--mock", action="store_true", help="Use simulator instead of serial port")
    args = parser.parse_args()

    out_path = args.output or os.path.join(settings.BASE_DIR, "ai", "collected_real_data.csv")
    if args.export_sqlite:
        exported = export_sqlite_episodes()
        if not exported.empty:
            append_to_dataset(exported, out_path)
            print(f"[AI DataCollector] Exported {len(exported)} SQLite samples -> {out_path}")
        else:
            print("[AI DataCollector] No telemetry rows available in SQLite.")
    else:
        recorded = collect_serial_episode(
            duration_sec=args.duration,
            label=args.label,
            scenario=args.scenario,
            output_csv=out_path,
            use_mock=args.mock,
        )
        print(f"[AI DataCollector] Captured {len(recorded)} sample(s) -> {out_path}")
