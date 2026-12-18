"""Stage 4 verification tests for Time-Series Feature Engineering, AI Training & Explainability."""

import os
import tempfile
import unittest

import joblib
import pandas as pd

from gateway.ai.anomaly_detector import AnomalyDetector
from gateway.ai.features import FEATURE_COLUMNS, extract_timeseries_features
from gateway.ai.train_model import generate_chronological_episodes, train_and_save
from gateway.config import settings


class TestStage4AI(unittest.TestCase):
    def test_feature_columns_and_episode_isolation(self) -> None:
        df = pd.DataFrame(
            [
                {"episode_id": "ep1", "temp": 26.0, "hum": 60.0, "light": 60},
                {"episode_id": "ep1", "temp": 27.5, "hum": 62.0, "light": 60},
                {"episode_id": "ep2", "temp": 34.0, "hum": 50.0, "light": 60},
            ]
        )
        feats = extract_timeseries_features(df)
        self.assertEqual(list(feats.columns), FEATURE_COLUMNS)
        # First sample of ep2 must have zero temp_rise_rate (no leakage from ep1!)
        self.assertEqual(feats.iloc[2]["temp_rise_rate"], 0.0)
        self.assertEqual(feats.iloc[1]["temp_rise_rate"], 1.5)

    def test_early_heat_climb_detected_below_30c(self) -> None:
        det = AnomalyDetector(consecutive_threshold=2)
        # Establish calm room baseline around 25.0C
        for _ in range(3):
            res = det.predict(25.0, 60.0, light=60.0)
            self.assertEqual(res["ai_status"], "Normal")

        # Rapid rise BEFORE hitting static 30C threshold (26.4 -> 27.9 -> 29.3)
        det.predict(26.4, 62.0, light=60.0)
        res2 = det.predict(27.9, 64.0, light=60.0)
        self.assertEqual(res2["ai_status"], "Anomaly")
        self.assertIn("Early rapid heat climb", res2["ai_reason"])

        # Cooling recovery returns cleanly to Normal
        rec = det.predict(26.0, 60.0, light=60.0)
        self.assertEqual(rec["ai_status"], "Normal")
        self.assertEqual(rec["ai_reason"], "Normal baseline")

    def test_saved_model_bundle_and_metrics(self) -> None:
        bundle = joblib.load(settings.AI_MODEL_PATH)
        self.assertEqual(bundle["version"], "2.0.0")
        self.assertEqual(bundle["feature_columns"], FEATURE_COLUMNS)
        metrics = bundle["test_metrics"]
        self.assertGreaterEqual(metrics["f1"], 0.88)
        self.assertGreaterEqual(metrics["roc_auc"], 0.95)


if __name__ == "__main__":
    unittest.main()
