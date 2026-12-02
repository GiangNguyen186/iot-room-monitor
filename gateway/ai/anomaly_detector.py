import os
from typing import Any, Dict
import joblib
import pandas as pd

from gateway.config import settings


class AnomalyDetector:
    """
    Bộ suy luận phát hiện bất thường nhiệt độ & độ ẩm thời gian thực (T09).
    Trả về chuẩn Data Contract: {"ai_status": "Normal" | "Anomaly", "ai_score": float}
    """

    def __init__(
        self,
        model_path: str = settings.AI_MODEL_PATH,
        consecutive_threshold: int = 2,
    ):
        if not os.path.exists(model_path):
            raise FileNotFoundError(
                f"Không tìm thấy tệp mô hình AI tại '{model_path}'. "
                "Hãy chạy 'python -m gateway.ai.train_model' trước."
            )
        self.model = joblib.load(model_path)
        self.consecutive_threshold = max(1, int(consecutive_threshold))
        self._anomaly_streak = 0

    def reset(self) -> None:
        """Đặt lại bộ đếm chuỗi bất thường liên tiếp."""
        self._anomaly_streak = 0

    def predict(self, temp: float, hum: float) -> Dict[str, Any]:
        """
        Dự đoán trạng thái môi trường từ cặp (temp, hum).
        - ai_score: thang [0.0, 1.0], càng gần 1.0 mức độ bất thường càng cao.
        """
        features = pd.DataFrame([[float(temp), float(hum)]], columns=["temp", "hum"])
        raw_pred = int(self.model.predict(features)[0])  # 1: Normal, -1: Anomaly
        decision_val = float(self.model.decision_function(features)[0])

        # Quy đổi decision_function (dương = bình thường, âm = bất thường) sang ai_score [0..1]
        ai_score = round(max(0.0, min(1.0, 0.5 - decision_val)), 3)

        if raw_pred == -1:
            self._anomaly_streak += 1
        else:
            self._anomaly_streak = 0

        is_confirmed_anomaly = self._anomaly_streak >= self.consecutive_threshold
        ai_status = "Anomaly" if is_confirmed_anomaly else "Normal"

        return {
            "ai_status": ai_status,
            "ai_score": ai_score,
            "raw_anomaly": raw_pred == -1,
        }


if __name__ == "__main__":
    # Kiểm thử đơn vị độc lập cho Buổi 4
    detector = AnomalyDetector(consecutive_threshold=1)

    test_cases = [
        ("Phòng tiêu chuẩn (27.5°C, 62%)", 27.5, 62.0, "Normal"),
        ("Phòng hơi ấm nhưng ổn định (29.2°C, 58%)", 29.2, 58.0, "Normal"),
        ("Tăng nhiệt đột biến (35.5°C, 85%)", 35.5, 85.0, "Anomaly"),
        ("Quá nhiệt khô (39.0°C, 32%)", 39.0, 32.0, "Anomaly"),
        ("Ẩm cao bất thường (26.0°C, 92%)", 26.0, 92.0, "Anomaly"),
    ]

    print("=== KIỂM THỬ SUY LUẬN MÔ-ĐUN ANOMALY DETECTOR (T09) ===")
    all_passed = True
    for desc, t_val, h_val, expected in test_cases:
        res = detector.predict(t_val, h_val)
        status = res["ai_status"]
        ok = status == expected
        all_passed = all_passed and ok
        mark = "PASS" if ok else "FAIL"
        print(f"[{mark}] {desc} -> ai_status={status}, ai_score={res['ai_score']}")

    assert all_passed, "Có test case phân loại AI chưa đạt kỳ vọng!"
    print("\nTẤT CẢ TEST CASE AI ĐỀU ĐẠT YÊU CẦU!")
