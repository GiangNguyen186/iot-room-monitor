import json
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from gateway.ai.anomaly_detector import AnomalyDetector
from gateway.config import settings
from gateway.core.coreiot_client import CoreIOTClient
from gateway.core.device_bridge import DeviceBridge
from gateway.main import IoTGatewayOrchestrator, atomic_write_json


class TestEndToEndIoTPipeline(unittest.TestCase):
    """Kiểm thử tích hợp toàn tuyến: Edge Bridge -> AI -> Gateway Orchestrator -> CoreIOT MQTT/RPC."""

    def test_01_device_bridge_mock_telemetry_and_commands(self):
        received = []
        bridge = DeviceBridge(use_mock=True, on_telemetry=received.append)
        bridge.start()
        try:
            deadline = time.time() + 4.0
            while len(received) < 1 and time.time() < deadline:
                time.sleep(0.1)

            self.assertGreaterEqual(len(received), 1, "DeviceBridge không sinh dữ liệu telemetry.")
            pkt = received[-1]
            for key in ("temp", "hum", "light", "fan_state", "mode"):
                self.assertIn(key, pkt)

            # Gửi lệnh bật quạt và chờ gói telemetry chu kỳ kế tiếp phản ánh trạng thái mới
            self.assertTrue(bridge.send_command({"cmd": "setFan", "value": True}))
            deadline = time.time() + 4.0
            while len(received) < 2 and time.time() < deadline:
                time.sleep(0.1)
            self.assertGreaterEqual(len(received), 2)
            self.assertTrue(received[-1]["fan_state"])
            self.assertEqual(received[-1]["mode"], "MANUAL")

            # Gửi lệnh chuyển về chế độ AUTO và chờ gói telemetry chu kỳ kế tiếp
            self.assertTrue(bridge.send_command({"cmd": "setMode", "value": "AUTO"}))
            deadline = time.time() + 4.0
            while len(received) < 3 and time.time() < deadline:
                time.sleep(0.1)
            self.assertGreaterEqual(len(received), 3)
            self.assertEqual(received[-1]["mode"], "AUTO")
        finally:
            bridge.stop()

    def test_02_ai_anomaly_detector_consecutive_trigger(self):
        detector = AnomalyDetector(consecutive_threshold=2)

        res_norm = detector.predict(26.5, 62.0)
        self.assertEqual(res_norm["ai_status"], "Normal")

        # Mẫu bất thường thứ 1: chưa kích hoạt ngay để chống nhiễu đơn điểm
        res_anom_1 = detector.predict(35.5, 88.0)
        self.assertEqual(res_anom_1["ai_status"], "Normal")

        # Mẫu bất thường thứ 2 liên tiếp: kích hoạt Anomaly
        res_anom_2 = detector.predict(36.0, 89.0)
        self.assertEqual(res_anom_2["ai_status"], "Anomaly")
        self.assertGreater(res_anom_2["ai_score"], 0.5)

        res_recover = detector.predict(26.0, 60.0)
        self.assertEqual(res_recover["ai_status"], "Normal")

    def test_03_coreiot_client_payload_and_rpc_roundtrip(self):
        rpc_calls = []

        def mock_rpc_handler(device, rpc):
            rpc_calls.append((device, rpc))
            if rpc["method"] == "setFan":
                return bool(rpc["params"])
            return False

        client = CoreIOTClient(
            host="localhost",
            port=1883,
            token="TEST_DUMMY_TOKEN",
            gateway_name="PC_Room_Gateway",
            child_device="YoloUNO_Room1",
            on_rpc_command=mock_rpc_handler,
        )
        client.connected = True
        client._child_registered = True

        mock_pub_info = MagicMock()
        mock_pub_info.rc = 0
        client.client.publish = MagicMock(return_value=mock_pub_info)

        sample_pkt = {
            "temp": 29.5,
            "hum": 65.0,
            "light": 70,
            "fan_state": False,
            "mode": "AUTO",
            "ble_active": True,
        }
        ai_res = {"ai_status": "Normal", "ai_score": 0.31}
        ok = client.publish_telemetry(sample_pkt, ai_res)
        self.assertTrue(ok)

        topic, raw_json = client.client.publish.call_args[0][:2]
        self.assertEqual(topic, "v1/gateway/telemetry")
        parsed = json.loads(raw_json)
        self.assertEqual(parsed["YoloUNO_Room1"][0]["values"]["temperature"], 29.5)

        # Giả lập lệnh RPC từ CoreIOT gửi xuống
        client.client.publish.reset_mock()
        fake_msg = MagicMock()
        fake_msg.topic = "v1/gateway/rpc"
        fake_msg.payload = json.dumps(
            {
                "device": "YoloUNO_Room1",
                "data": {"id": 99, "method": "setFan", "params": True},
            }
        ).encode("utf-8")

        client._on_message(client.client, None, fake_msg)
        self.assertEqual(len(rpc_calls), 1)
        ack_topic, ack_raw = client.client.publish.call_args[0][:2]
        self.assertEqual(ack_topic, "v1/gateway/rpc")
        self.assertEqual(json.loads(ack_raw), {"device": "YoloUNO_Room1", "id": 99, "data": True})

    def test_04_orchestrator_ipc_and_rpc_integration(self):
        token_val = (
            settings.COREIOT_GATEWAY_TOKEN
            if settings.COREIOT_GATEWAY_TOKEN
            and settings.COREIOT_GATEWAY_TOKEN not in ("YOUR_GATEWAY_ACCESS_TOKEN", "DAN_ACCESS_TOKEN_CUA_BAN_VAO_DAY")
            else "TEST_DUMMY_TOKEN"
        )
        with patch.object(settings, "COREIOT_GATEWAY_TOKEN", token_val):
            orch = IoTGatewayOrchestrator()
            orch.cloud.publish_telemetry = MagicMock(return_value=True)

            orch._on_device_telemetry(
                {
                    "temp": 27.5,
                    "hum": 60.0,
                    "light": 80,
                    "fan_state": False,
                    "mode": "AUTO",
                    "ip": "192.168.1.50",
                    "ble_active": True,
                    "source": "mock",
                }
            )
            self.assertIsNotNone(orch._latest_snapshot)
            self.assertFalse(orch._latest_snapshot["fan_state"])

            res = orch._on_cloud_rpc("YoloUNO_Room1", {"method": "setFan", "params": True})
            self.assertTrue(res)
            self.assertTrue(orch._latest_snapshot["fan_state"])
            self.assertEqual(orch._latest_snapshot["mode"], "MANUAL")

        with tempfile.TemporaryDirectory() as tmpdir:
            test_file = os.path.join(tmpdir, "state.json")
            atomic_write_json(test_file, {"ok": True})
            with open(test_file, "r", encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"ok": True})


if __name__ == "__main__":
    unittest.main(verbosity=2)
