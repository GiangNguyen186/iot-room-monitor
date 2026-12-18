"""Stage 5 verification tests for Unslopped Multi-Room Local Web UI (T10, N06)."""

import json
import os
import re
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

import uvicorn

from gateway.storage.db_manager import DatabaseManager, PRIMARY_ROOM_ID
from gateway.ui.local_dashboard import create_app


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class TestStage5WebUI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "web_ui_test.db")
        self.db = DatabaseManager(db_path=self.db_path)
        self.port = _pick_free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.app = create_app(db=self.db, auto_start_embedded=True)

        # Avoid 10s offline DNS timeout stall and hardware dependency during unit test
        from unittest.mock import patch
        from gateway.config import settings
        self._cloud_patch = patch("gateway.main.CoreIOTClient.connect", return_value=False)
        self._mock_patch = patch.object(settings, "USE_MOCK_DEVICE", True)
        self._cloud_patch.start()
        self._mock_patch.start()

        cfg = uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning")
        self.server = uvicorn.Server(cfg)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()

        deadline = time.time() + 5.0
        while not self.server.started and time.time() < deadline:
            time.sleep(0.05)

    def tearDown(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5.0)
        self._mock_patch.stop()
        self._cloud_patch.stop()
        self.db.close()
        self.tmpdir.cleanup()

    def _req(self, path: str, method: str = "GET", body: dict = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=4.0) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, raw
        except urllib.error.HTTPError as err:
            try:
                return err.code, err.read().decode("utf-8")
            finally:
                err.close()

    def test_unslopped_assets_zero_emojis_served(self) -> None:
        status, html = self._req("/")
        self.assertEqual(status, 200)
        self.assertIn("SmartRoom GW", html)
        self.assertIn("unslop", html)
        # Ensure no leftover AI-slop emojis in rendered HTML
        emoji_re = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
        self.assertIsNone(emoji_re.search(html))

        css_status, css_body = self._req("/static/styles.css")
        self.assertEqual(css_status, 200)
        self.assertIn("--bg-page: #141415", css_body)

    def test_multi_room_crud_primary_protection_and_commands(self) -> None:
        # Wait briefly for embedded simulator tick
        time.sleep(0.3)
        status, raw = self._req("/api/state")
        self.assertEqual(status, 200)
        payload = json.loads(raw)
        self.assertEqual(payload["rooms"][0]["room_id"], PRIMARY_ROOM_ID)
        self.assertEqual(payload["rooms"][0]["backend_type"], "hardware")

        # Cannot delete primary hardware room
        del_p_status, _ = self._req(f"/api/rooms/{PRIMARY_ROOM_ID}", method="DELETE")
        self.assertEqual(del_p_status, 400)

        # Create Python-simulated room
        c_status, c_raw = self._req(
            "/api/rooms",
            method="POST",
            body={
                "room_id": "SimRoom_Server2",
                "display_name": "Phòng Server 2",
                "profile": "server_closet",
                "temp_threshold": 28.0,
                "temp_hysteresis": 26.5,
                "light_threshold": 25,
            },
        )
        self.assertEqual(c_status, 201)
        created = json.loads(c_raw)["room"]
        self.assertEqual(created["backend_type"], "simulator")
        self.assertFalse(created["is_primary"])

        # Dispatch fan command + heat_spike injection to simulated room
        cmd_st, _ = self._req(
            "/api/rooms/SimRoom_Server2/command",
            method="POST",
            body={"method": "setFan", "params": True},
        )
        self.assertEqual(cmd_st, 200)

        time.sleep(0.5)
        _, state_after = self._req("/api/state?room_id=SimRoom_Server2")
        parsed_after = json.loads(state_after)
        self.assertEqual([r["room_id"] for r in parsed_after["rooms"]], [PRIMARY_ROOM_ID, "SimRoom_Server2"])
        self.assertTrue(any(c["room_id"] == "SimRoom_Server2" and c["method"] == "setFan" for c in parsed_after["commands"]))
        # Verify live orchestrator populated real-time telemetry for primary room
        self.assertIsNotNone(parsed_after["rooms"][0]["live"])
        # Verify offline outbox buffered telemetry since cloud MQTT connect returned False
        self.assertGreaterEqual(parsed_after["gateway"]["outbox_count"], 1)

        # Acknowledge N06 ROOM_ADDED event + export CSV
        events = parsed_after["events"]
        self.assertGreaterEqual(len(events), 1)
        ev_id = events[0]["id"]
        ack_st, _ = self._req(f"/api/events/{ev_id}/ack", method="POST", body={"note": "Checked"})
        self.assertEqual(ack_st, 200)

        csv_st, csv_body = self._req("/api/events/export.csv")
        self.assertEqual(csv_st, 200)
        self.assertIn("SimRoom_Server2", csv_body)

        # Delete simulated room succeeds
        del_s_status, _ = self._req("/api/rooms/SimRoom_Server2", method="DELETE")
        self.assertEqual(del_s_status, 200)


if __name__ == "__main__":
    unittest.main()
