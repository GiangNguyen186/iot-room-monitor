"""Stage 1 verification tests for Data Contract & SQLite DatabaseManager."""

import csv
import io
import os
import tempfile
import threading
import unittest

from gateway.storage.db_manager import DatabaseManager, PRIMARY_ROOM_ID


class TestDatabaseManager(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_gateway.db")
        self.db = DatabaseManager(db_path=self.db_path)

    def tearDown(self) -> None:
        self.db.close()
        self.tmpdir.cleanup()

    def test_primary_room_seeded_and_protected(self) -> None:
        rooms = self.db.list_rooms()
        self.assertEqual(len(rooms), 1)
        primary = rooms[0]
        self.assertEqual(primary["room_id"], PRIMARY_ROOM_ID)
        self.assertTrue(primary["is_primary"])
        self.assertEqual(primary["backend_type"], "hardware")

        with self.assertRaises(ValueError):
            self.db.delete_room(PRIMARY_ROOM_ID)

    def test_create_update_delete_simulated_room(self) -> None:
        sim = self.db.create_simulated_room(
            room_id="SimRoom_Lab2",
            display_name="Phòng Lab Server",
            profile="server_closet",
            temp_threshold=28.0,
            temp_hysteresis=26.5,
        )
        self.assertFalse(sim["is_primary"])
        self.assertEqual(sim["backend_type"], "simulator")
        self.assertEqual(sim["profile"], "server_closet")

        rooms = self.db.list_rooms()
        self.assertEqual([r["room_id"] for r in rooms], [PRIMARY_ROOM_ID, "SimRoom_Lab2"])

        # Reject duplicate room_id or invalid hysteresis > threshold
        with self.assertRaises(ValueError):
            self.db.create_simulated_room("SimRoom_Lab2", "Duplicate")
        with self.assertRaises(ValueError):
            self.db.update_room_config("SimRoom_Lab2", temp_threshold=25.0, temp_hysteresis=26.0)

        self.assertTrue(self.db.delete_room("SimRoom_Lab2"))
        self.assertIsNone(self.db.get_room("SimRoom_Lab2"))

    def test_telemetry_and_outbox_fifo(self) -> None:
        row_id = self.db.insert_telemetry(
            room_id=PRIMARY_ROOM_ID,
            temp=29.4,
            hum=61.2,
            light=74,
            fan_state=False,
            mode="AUTO",
            source="ble",
            ai_status="Normal",
            ai_score=0.12,
            ai_reason="Normal baseline",
            seq_id=42,
            rssi_dbm=-63,
            packet_loss_pct=1.5,
            gateway_latency_ms=3.8,
        )
        self.assertGreater(row_id, 0)
        hist = self.db.get_telemetry_history(room_id=PRIMARY_ROOM_ID, limit=10)
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["source"], "ble")
        self.assertEqual(hist[0]["rssi_dbm"], -63)

        id1 = self.db.enqueue_outbox(PRIMARY_ROOM_ID, "v1/gateway/telemetry", {"seq": 1}, ts_ms=1001)
        id2 = self.db.enqueue_outbox(PRIMARY_ROOM_ID, "v1/gateway/telemetry", {"seq": 2}, ts_ms=1002)
        self.assertEqual(self.db.count_outbox(), 2)
        batch = self.db.peek_outbox(limit=5)
        self.assertEqual([b["id"] for b in batch], [id1, id2])
        self.db.mark_outbox_failed(id1, "broker timeout")
        self.assertEqual(self.db.peek_outbox(limit=1)[0]["attempts"], 1)
        deleted = self.db.delete_outbox_ids([id1, id2])
        self.assertEqual(deleted, 2)
        self.assertEqual(self.db.count_outbox(), 0)

    def test_n06_events_ack_and_csv_export(self) -> None:
        ev1 = self.db.insert_event(
            room_id=PRIMARY_ROOM_ID,
            category="AI_ANOMALY",
            severity="MAJOR",
            message="Rapid temp rise detected (+1.8 C in 6s)",
            details={"temp_roc": 0.30},
        )
        self.db.insert_event(
            room_id=PRIMARY_ROOM_ID,
            category="OVER_TEMP",
            severity="CRITICAL",
            message="Temperature exceeded 30.0 C",
        )
        stats = self.db.get_event_stats()
        self.assertEqual(stats["total"], 2)
        self.assertEqual(stats["unacknowledged"], 2)
        self.assertEqual(stats["by_severity"]["CRITICAL"], 1)

        self.assertTrue(self.db.acknowledge_event(ev1, note="Verified by operator"))
        stats_after = self.db.get_event_stats()
        self.assertEqual(stats_after["unacknowledged"], 1)

        csv_text = self.db.export_events_csv()
        rows = list(csv.DictReader(io.StringIO(csv_text)))
        self.assertEqual(len(rows), 2)

    def test_multithreaded_concurrent_writes(self) -> None:
        errors = []

        def worker(worker_idx: int) -> None:
            try:
                for step in range(25):
                    self.db.insert_telemetry(
                        room_id=PRIMARY_ROOM_ID,
                        temp=26.0 + worker_idx * 0.1,
                        hum=60.0,
                        light=50,
                        fan_state=False,
                        mode="AUTO",
                        source="serial",
                        seq_id=worker_idx * 100 + step,
                    )
                    self.db.enqueue_ui_command(
                        room_id=PRIMARY_ROOM_ID,
                        method="setFan",
                        params=bool(step % 2),
                    )
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertEqual(len(self.db.get_telemetry_history(PRIMARY_ROOM_ID, limit=200)), 100)
        pending = self.db.fetch_pending_ui_commands(limit=200)
        self.assertEqual(len(pending), 100)
        self.db.mark_ui_command(pending[0]["id"], "done")
        self.assertEqual(len(self.db.fetch_pending_ui_commands(limit=200)), 99)


if __name__ == "__main__":
    unittest.main()
