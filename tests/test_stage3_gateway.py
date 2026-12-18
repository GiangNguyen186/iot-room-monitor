"""Stage 3 verification tests for Multi-Room DeviceBridge, BLE Failover, Store-and-Forward & Orchestrator."""

import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock

from gateway.core.coreiot_client import CoreIOTClient
from gateway.core.device_bridge import BleLinkTracker, DeviceBridge, parse_ble_payload
from gateway.main import IoTGatewayOrchestrator
from gateway.storage.db_manager import DatabaseManager, PRIMARY_ROOM_ID


class TestStage3GatewayCore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "gateway_stage3.db")
        self.db = DatabaseManager(db_path=self.db_path)

    def tearDown(self) -> None:
        self.db.close()
        self.tmpdir.cleanup()

    def test_ble_payload_parsers_and_packet_loss(self) -> None:
        # 1. GATT JSON format from ESP32-S3 firmware (including live link RSSI)
        gatt = parse_ble_payload('{"d":"YoloUNO_Room1","s":12,"t":28.7,"h":61.5,"l":70,"f":1,"m":"M","ok":1,"r":-62}')
        self.assertIsNotNone(gatt)
        assert gatt is not None
        self.assertEqual(gatt["seq_id"], 12)
        self.assertEqual(gatt["temp"], 28.7)
        self.assertTrue(gatt["fan_state"])
        self.assertEqual(gatt["mode"], "MANUAL")
        self.assertEqual(gatt["rssi_dbm"], -62)

        # 2. Compact 0xFFE0 Scan Response CSV format
        csv_pkt = parse_ble_payload("29.4,64.2,48,0,A,15")
        self.assertIsNotNone(csv_pkt)
        assert csv_pkt is not None
        self.assertEqual(csv_pkt["temp"], 29.4)
        self.assertEqual(csv_pkt["light"], 48)
        self.assertEqual(csv_pkt["seq_id"], 15)
        self.assertEqual(csv_pkt["mode"], "AUTO")

        # 3. Legacy Key-Value Advertising Data
        kv_pkt = parse_ble_payload("T:27.5,H:60.0,S:20")
        self.assertIsNotNone(kv_pkt)
        assert kv_pkt is not None
        self.assertEqual(kv_pkt["hum"], 60.0)
        self.assertEqual(kv_pkt["seq_id"], 20)

        # 4. Packet loss tracker (10, 11, 13 -> missed seq 12 -> 1 / 4 = 25%)
        tracker = BleLinkTracker()
        tracker.observe(10)
        tracker.observe(11)
        loss = tracker.observe(13)
        self.assertEqual(loss, 25.0)
        # MCU reboot (seq resets to 1) should not explode packet loss
        tracker.observe(1)
        self.assertEqual(tracker.packet_loss_pct, 20.0)

    def test_multi_room_simulator_and_ble_failover(self) -> None:
        self.db.create_simulated_room("SimRoom_Server", "Server Closet", profile="server_closet")
        received = []
        bridge = DeviceBridge(use_mock=True, channel_mode="auto_failover", on_telemetry=received.append)
        bridge.sync_rooms(self.db.list_rooms(enabled_only=True))

        # Verify simulator runner responds immediately to commands & fault injection
        ok, lat, detail = bridge.dispatch_command("SimRoom_Server", "setFan", True, cmd_id="c1")
        self.assertTrue(ok)
        self.assertGreaterEqual(lat, 0.0)
        ok_inj, _, _ = bridge.dispatch_command("SimRoom_Server", "simInject", {"scenario": "heat_spike", "ticks": 4})
        self.assertTrue(ok_inj)

        # Repeated sync_rooms() from DB (sim_scenario='normal') must NOT wipe out live simInject scenario
        bridge.sync_rooms(self.db.list_rooms(enabled_only=True))
        self.assertEqual(bridge._sim_runners["SimRoom_Server"].scenario, "heat_spike")
        self.assertEqual(bridge._sim_runners["SimRoom_Server"]._scenario_ticks, 4)

        # Step simulator manually and inspect packet
        pkt = bridge._sim_runners["SimRoom_Server"].step()
        self.assertEqual(pkt["room_id"], "SimRoom_Server")
        self.assertEqual(pkt["source"], "simulator")
        self.assertTrue(pkt["fan_state"])

        # Test BLE failover when serial is stale while BLE has recent reading
        bridge._primary_last_serial_ts = time.time() - 15.0
        bridge._primary_last_ble_ts = time.time()
        bridge._primary_ble_rssi = -61
        bridge._primary_ble_payload = {
            "device": PRIMARY_ROOM_ID,
            "seq_id": 88,
            "temp": 29.9,
            "hum": 65.0,
            "light": 55,
            "fan_state": False,
            "mode": "AUTO",
            "sensor_ok": True,
        }
        bridge._running = True
        try:
            # Trigger one BLE failover evaluation manually matching supervisor condition
            norm = bridge._normalize_hardware_payload(bridge._primary_ble_payload, source="ble")
            self.assertIsNotNone(norm)
            assert norm is not None
            self.assertEqual(norm["source"], "ble")
            self.assertEqual(norm["rssi_dbm"], -61)
            self.assertEqual(norm["room_type"], "hardware")
        finally:
            bridge._running = False

    def test_store_and_forward_outbox_and_multidevice_rpc(self) -> None:
        self.db.create_simulated_room("SimRoom_2", "Bedroom Sim", profile="bedroom")
        cloud = CoreIOTClient(token="unit-test-token", db=self.db)
        cloud.client = MagicMock()
        mock_pub = MagicMock()
        mock_pub.rc = 0
        cloud.client.publish.return_value = mock_pub

        # Disconnected -> must enqueue into SQLite offline_outbox
        cloud.connected = False
        sent = cloud.publish_telemetry(
            {
                "room_id": "SimRoom_2",
                "temp": 26.8,
                "hum": 58.0,
                "light": 40,
                "fan_state": False,
                "mode": "AUTO",
                "source": "simulator",
                "timestamp": 1733200001000,
            },
            {"ai_status": "Normal", "ai_score": 0.11, "ai_reason": "Normal baseline"},
            gateway_latency_ms=2.4,
        )
        self.assertFalse(sent)
        self.assertEqual(self.db.count_outbox(), 1)

        # Reconnect -> flush_outbox replays queued packets FIFO and empties table
        cloud.connected = True
        replayed = cloud.flush_outbox(batch_size=10)
        self.assertEqual(replayed, 1)
        self.assertEqual(self.db.count_outbox(), 0)
        cloud.client.publish.assert_called()

        # Verify dynamic RPC routing reaches SimRoom_2
        rpc_calls = []
        cloud.set_known_devices({PRIMARY_ROOM_ID, "SimRoom_2"})
        cloud.set_rpc_handler(lambda dev, req: (rpc_calls.append((dev, req)) or True))
        msg = MagicMock()
        msg.topic = CoreIOTClient.TOPIC_GATEWAY_RPC
        msg.payload = b'{"device": "SimRoom_2", "data": {"id": 99, "method": "setFan", "params": true}}'
        cloud._on_message(cloud.client, None, msg)
        self.assertEqual(rpc_calls, [("SimRoom_2", {"method": "setFan", "params": True})])

    def test_orchestrator_ui_queue_and_persistence(self) -> None:
        self.db.create_simulated_room("SimRoom_Lab", "Lab Room", profile="lab_room")
        bridge = DeviceBridge(use_mock=True)
        cloud = CoreIOTClient(token="unit-test-token", db=self.db)
        cloud.client = MagicMock()
        mock_pub = MagicMock()
        mock_pub.rc = 0
        cloud.client.publish.return_value = mock_pub
        cloud.connected = True

        orch = IoTGatewayOrchestrator(db=self.db, bridge=bridge, cloud=cloud)
        self.db.enqueue_ui_command("SimRoom_Lab", "setFan", True, origin="local_web")
        orch._process_ui_command_queue()

        cmds = self.db.list_commands("SimRoom_Lab")
        self.assertEqual(len(cmds), 1)
        self.assertEqual(cmds[0]["status"], "acked")

        # Feed telemetry through orchestrator and confirm persistence + BLE failover N06 logging
        orch._on_device_telemetry(
            {
                "room_id": PRIMARY_ROOM_ID,
                "seq_id": 5,
                "temp": 28.0,
                "hum": 60.0,
                "light": 70,
                "fan_state": False,
                "mode": "AUTO",
                "source": "serial",
                "sensor_ok": True,
                "timestamp": 1733200002000,
            }
        )
        orch._on_device_telemetry(
            {
                "room_id": PRIMARY_ROOM_ID,
                "seq_id": 6,
                "temp": 31.2,
                "hum": 68.0,
                "light": 65,
                "fan_state": True,
                "mode": "AUTO",
                "source": "ble",
                "rssi_dbm": -64,
                "sensor_ok": True,
                "timestamp": 1733200004000,
            }
        )
        events = self.db.list_events(room_id=PRIMARY_ROOM_ID)
        categories = {e["category"] for e in events}
        self.assertIn("OVER_TEMP", categories)
        self.assertIn("BLE_FAILOVER", categories)


if __name__ == "__main__":
    unittest.main()
