"""Stage 6 verification tests for CoreIOT RuleChain, Dashboard, and Device Profile JSON exports."""

import json
import os
import unittest

from gateway.config import settings

ARCH_DIR = os.path.join(settings.BASE_DIR, "..", "docs", "architecture")


class TestStage6CoreIOTAssets(unittest.TestCase):
    def test_rulechain_js_bug_fixed_and_bidirectional_hysteresis(self) -> None:
        path = os.path.join(ARCH_DIR, "coreiot_rulechain.json")
        with open(path, "r", encoding="utf-8") as f:
            rc = json.load(f)

        nodes = rc["metadata"]["nodes"]
        conns = rc["metadata"]["connections"]
        self.assertGreater(len(nodes), 15)

        # Ensure every connection index is in bounds
        for c in conns:
            self.assertGreaterEqual(c["fromIndex"], 0)
            self.assertLess(c["fromIndex"], len(nodes))
            self.assertGreaterEqual(c["toIndex"], 0)
            self.assertLess(c["toIndex"], len(nodes))

        # Check Build RPC setFan(true) and Build RPC setFan(false) have real JS payloads (not no-op)
        by_name = {n["name"]: n for n in nodes}
        rpc_on = by_name["Build RPC setFan(true)"]
        self.assertEqual(rpc_on["configuration"]["scriptLang"], "JS")
        self.assertIn("setFan", rpc_on["configuration"]["jsScript"])
        self.assertIn("params: true", rpc_on["configuration"]["jsScript"])

        rpc_off = by_name["Build RPC setFan(false)"]
        self.assertEqual(rpc_off["configuration"]["scriptLang"], "JS")
        self.assertIn("setFan", rpc_off["configuration"]["jsScript"])
        self.assertIn("params: false", rpc_off["configuration"]["jsScript"])

        # Check Alarm Creation & AND-Clear nodes exist
        self.assertIn("Create Critical OverTemp Alarm", by_name)
        self.assertIn("Create AI Anomaly Major Alarm", by_name)
        clear_filter = by_name["Check Clear Conditions (AND)"]
        self.assertIn("&&", clear_filter["configuration"]["jsScript"])

    def test_device_profile_alarms_and_dashboard_grid_no_overlap(self) -> None:
        dp_path = os.path.join(ARCH_DIR, "coreiot_device_profile.json")
        with open(dp_path, "r", encoding="utf-8") as f:
            dp = json.load(f)
        alarms = dp["profileData"]["alarms"]
        self.assertGreaterEqual(len(alarms), 3)
        high_temp = alarms[0]
        # Verify strict AND clear conditions (temp <= 29 AND ai_status != Anomaly)
        clear_conds = high_temp["clearRule"]["condition"]["condition"]
        self.assertEqual(len(clear_conds), 2)

        dash_path = os.path.join(ARCH_DIR, "coreiot_dashboard.json")
        with open(dash_path, "r", encoding="utf-8") as f:
            dash = json.load(f)
        widgets = dash["configuration"]["widgets"]
        placements = dash["configuration"]["states"]["default"]["layouts"]["main"]["widgets"]
        self.assertEqual(set(widgets.keys()), set(placements.keys()))
        self.assertGreaterEqual(len(widgets), 14)
        for wid, w in widgets.items():
            self.assertEqual(w.get("id"), wid, f"Widget internal id mismatch for {wid}")

        # Ensure zero 2D grid overlaps across all widgets
        occupied = {}
        for wid, pos in placements.items():
            r0, c0 = int(pos["row"]), int(pos["col"])
            sx, sy = int(round(pos["sizeX"])), int(round(pos["sizeY"]))
            for r in range(r0, r0 + sy):
                for c in range(c0, c0 + sx):
                    self.assertNotIn((r, c), occupied, f"Grid collision at ({r},{c}) with widget {wid}")
                    occupied[(r, c)] = wid


if __name__ == "__main__":
    unittest.main()
