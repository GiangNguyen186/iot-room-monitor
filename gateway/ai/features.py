"""Shared feature engineering & explainable diagnosis for SmartRoom Time-Series AI (T09).

Used identically by offline training (`train_model.py`) and live inference (`anomaly_detector.py`)
to eliminate training-serving skew.
"""

from __future__ import annotations

from collections import deque
from typing import Any, Deque, Dict, List, Optional

import pandas as pd

FEATURE_COLUMNS: List[str] = [
    "temp",
    "hum",
    "light",
    "temp_rise_rate",
    "hum_rise_rate",
    "temp_dev_pos",
]


def extract_timeseries_features(
    df: pd.DataFrame,
    episode_col: str = "episode_id",
    window_size: int = 5,
) -> pd.DataFrame:
    """Compute physical + temporal features grouped cleanly by independent episode."""
    work = df.copy()
    if episode_col not in work.columns:
        work[episode_col] = "ep_default"
    if "light" not in work.columns:
        work["light"] = 60.0

    grouped = work.groupby(episode_col, sort=False)

    temp_diff = grouped["temp"].diff().fillna(0.0)
    hum_diff = grouped["hum"].diff().fillna(0.0)
    rolling_prev_temp = grouped["temp"].transform(
        lambda s: s.shift(1).rolling(window=window_size, min_periods=1).mean()
    )
    rolling_prev_temp = rolling_prev_temp.fillna(work["temp"])

    feat = pd.DataFrame(
        {
            "temp": work["temp"].astype(float),
            "hum": work["hum"].astype(float),
            "light": work["light"].astype(float),
            "temp_rise_rate": temp_diff.clip(lower=0.0).round(4),
            "hum_rise_rate": hum_diff.clip(lower=0.0).round(4),
            "temp_dev_pos": (work["temp"] - rolling_prev_temp).clip(lower=0.0).round(4),
        },
        index=work.index,
    )
    return feat[FEATURE_COLUMNS]


class SlidingWindowFeatureBuffer:
    """Maintains per-room rolling state for real-time 6-feature extraction."""

    def __init__(self, window_size: int = 5) -> None:
        self.window_size = max(2, int(window_size))
        self._temps: Deque[float] = deque(maxlen=self.window_size)
        self._prev_temp: Optional[float] = None
        self._prev_hum: Optional[float] = None

    def reset(self) -> None:
        self._temps.clear()
        self._prev_temp = None
        self._prev_hum = None

    def update(self, temp: float, hum: float, light: float = 60.0) -> Dict[str, float]:
        t_val = float(temp)
        h_val = float(hum)
        l_val = float(light)

        temp_diff = (t_val - self._prev_temp) if self._prev_temp is not None else 0.0
        hum_diff = (h_val - self._prev_hum) if self._prev_hum is not None else 0.0
        ma_prev = (sum(self._temps) / len(self._temps)) if self._temps else t_val

        features = {
            "temp": t_val,
            "hum": h_val,
            "light": l_val,
            "temp_rise_rate": round(max(0.0, temp_diff), 4),
            "hum_rise_rate": round(max(0.0, hum_diff), 4),
            "temp_dev_pos": round(max(0.0, t_val - ma_prev), 4),
        }

        self._prev_temp = t_val
        self._prev_hum = h_val
        self._temps.append(t_val)
        return features


def explain_anomaly(
    features: Dict[str, Any],
    is_anomaly: bool,
    temp_threshold: float = 30.0,
) -> str:
    """Produce concise human-readable diagnostic cause for the AI outcome."""
    if not is_anomaly:
        return "Normal baseline"

    t = float(features.get("temp", 0.0))
    h = float(features.get("hum", 0.0))
    l = float(features.get("light", 50.0))
    t_rise = float(features.get("temp_rise_rate", 0.0))
    h_rise = float(features.get("hum_rise_rate", 0.0))
    t_dev = float(features.get("temp_dev_pos", 0.0))

    if t < temp_threshold and (t_rise >= 0.45 or t_dev >= 0.9):
        return f"Early rapid heat climb (+{max(t_rise, t_dev):.2f} C)"
    if t >= temp_threshold and h >= 80.0:
        return "Over-temperature & oppressive humidity"
    if t >= temp_threshold:
        return f"Over-temperature heat stress ({t:.1f} C)"
    if h >= 82.0 or h_rise >= 4.0:
        return f"Abnormal humidity surge ({h:.1f}%)"
    if t <= 20.5:
        return f"Abnormal low-temperature chill ({t:.1f} C)"
    if h <= 36.0:
        return f"Abnormal dry environment ({h:.1f}%)"
    if l <= 12.0:
        return f"Abnormal ambient light drop ({l:.0f}%)"
    return "Multivariate pattern shift"
