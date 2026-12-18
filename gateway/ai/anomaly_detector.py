"""Real-time Time-Series & Explainable AI Anomaly Detector (T09)."""

from __future__ import annotations

import os
from typing import Any, Dict, List

import joblib
import pandas as pd

from gateway.ai.features import (
    FEATURE_COLUMNS,
    SlidingWindowFeatureBuffer,
    explain_anomaly,
)
from gateway.config import settings


class AnomalyDetector:
    """Real-time multi-variate time-series anomaly detector with explainable causes."""

    def __init__(
        self,
        model_path: str = settings.AI_MODEL_PATH,
        consecutive_threshold: int = 2,
        temp_threshold: float = settings.TEMP_HIGH_THRESHOLD,
    ):
        if not os.path.exists(model_path):
            raise FileNotFoundError(
                f"AI model not found at '{model_path}'. Run 'python -m gateway.ai.train_model' first."
            )
        loaded = joblib.load(model_path)
        if isinstance(loaded, dict) and "pipeline" in loaded:
            self.model = loaded["pipeline"]
            self.feature_columns: List[str] = list(loaded.get("feature_columns", FEATURE_COLUMNS))
            self.decision_offset = float(loaded.get("decision_offset", 0.0))
        else:
            # Backward compatibility with legacy v1 model files
            self.model = loaded
            self.feature_columns = ["temp", "hum"]
            self.decision_offset = 0.0

        self.consecutive_threshold = max(1, int(consecutive_threshold))
        self.temp_threshold = float(temp_threshold)
        self._anomaly_streak = 0
        self._buffer = SlidingWindowFeatureBuffer(window_size=5)

    def reset(self) -> None:
        self._anomaly_streak = 0
        self._buffer.reset()

    def predict(
        self,
        temp: float,
        hum: float,
        light: float = 60.0,
    ) -> Dict[str, Any]:
        """Classify live reading using sliding-window features & consecutive smoothing."""
        feat_dict = self._buffer.update(temp=temp, hum=hum, light=light)
        row = [[feat_dict[col] for col in self.feature_columns]]
        df_in = pd.DataFrame(row, columns=self.feature_columns)

        decision_val = float(self.model.decision_function(df_in)[0]) - self.decision_offset
        raw_anomaly = decision_val < 0.0
        ai_score = round(max(0.0, min(1.0, 0.5 - decision_val)), 3)

        if raw_anomaly:
            self._anomaly_streak += 1
        else:
            self._anomaly_streak = 0

        confirmed = self._anomaly_streak >= self.consecutive_threshold
        ai_status = "Anomaly" if confirmed else "Normal"
        ai_reason = explain_anomaly(
            features=feat_dict,
            is_anomaly=confirmed or raw_anomaly,
            temp_threshold=self.temp_threshold,
        )
        if ai_status == "Normal" and not raw_anomaly:
            ai_reason = "Normal baseline"

        return {
            "ai_status": ai_status,
            "ai_score": ai_score,
            "raw_anomaly": raw_anomaly,
            "ai_reason": ai_reason,
            "features": feat_dict,
        }


if __name__ == "__main__":
    det = AnomalyDetector(consecutive_threshold=1)
    samples = [
        ("Normal nominal", 27.5, 62.0, 65.0),
        ("Early climb 1", 28.4, 64.0, 65.0),
        ("Early climb 2 (<30C!)", 29.7, 67.0, 65.0),
        ("Critical heat", 35.5, 88.0, 50.0),
        ("Cool recovery", 26.5, 61.0, 65.0),
    ]
    for desc, t, h, l in samples:
        out = det.predict(t, h, l)
        print(f"{desc:25s} -> {out['ai_status']:7s} score={out['ai_score']:.3f} reason={out['ai_reason']}")
