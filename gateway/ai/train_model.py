import argparse
import os
import random
import time
import joblib
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.metrics import classification_report, confusion_matrix
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from gateway.config import settings
from gateway.core.device_bridge import DeviceBridge


def collect_live_samples(duration_sec: int) -> pd.DataFrame:
    """Thu thập mẫu thực tế từ DeviceBridge (Mock hoặc Yolo UNO thật) trong N giây."""
    rows = []

    def _on_data(pkt: dict) -> None:
        rows.append({"temp": pkt["temp"], "hum": pkt["hum"], "label": 1})

    bridge = DeviceBridge(on_telemetry=_on_data)
    bridge.start()
    print(f"[INFO] Đang thu thập dữ liệu cảm biến trong {duration_sec} giây...")
    try:
        time.sleep(duration_sec)
    finally:
        bridge.stop()

    return pd.DataFrame(rows)


def generate_training_dataset(
    n_normal: int = 450, n_anomaly: int = 50, seed: int = 42
) -> pd.DataFrame:
    """
    Tạo bộ dữ liệu vi khí hậu phòng học/phòng ở Việt Nam:
    - label =  1: Trạng thái bình thường (23.0°C - 30.2°C, 48% - 74%)
    - label = -1: Trạng thái bất thường (quá nóng, quá lạnh, ẩm cao đột biến hoặc khô hạn)
    """
    rng = random.Random(seed)
    records = []

    # 1. Dữ liệu bình thường (Normal)
    for _ in range(n_normal):
        temp = round(rng.gauss(27.5, 1.3), 2)
        temp = max(23.0, min(30.2, temp))
        # Độ ẩm tương quan nghịch nhẹ với nhiệt độ trong điều kiện phòng thường
        hum = round(64.0 - (temp - 27.5) * 2.2 + rng.gauss(0, 3.5), 2)
        hum = max(48.0, min(74.0, hum))
        records.append({"temp": temp, "hum": hum, "label": 1})

    # 2. Dữ liệu bất thường (Anomaly) - 4 kịch bản sự cố môi trường
    for i in range(n_anomaly):
        scenario = i % 4
        if scenario == 0:
            # Quá nhiệt / nguy cơ cháy hoặc hỏng điều hòa
            temp = round(rng.uniform(33.0, 42.0), 2)
            hum = round(rng.uniform(30.0, 65.0), 2)
        elif scenario == 1:
            # Nóng ẩm ngột ngạt bất thường
            temp = round(rng.uniform(32.5, 38.0), 2)
            hum = round(rng.uniform(82.0, 96.0), 2)
        elif scenario == 2:
            # Ẩm cao đột biến (rò rỉ nước / nồm ẩm nặng)
            temp = round(rng.uniform(22.0, 29.0), 2)
            hum = round(rng.uniform(85.0, 97.0), 2)
        else:
            # Khô hanh hoặc lạnh sâu bất thường
            temp = round(rng.uniform(14.0, 19.0), 2)
            hum = round(rng.uniform(22.0, 36.0), 2)

        records.append({"temp": temp, "hum": hum, "label": -1})

    rng.shuffle(records)
    return pd.DataFrame(records)


def train_and_save(collect_seconds: int = 0) -> str:
    df = generate_training_dataset(n_normal=450, n_anomaly=50, seed=42)

    if collect_seconds > 0:
        live_df = collect_live_samples(collect_seconds)
        if not live_df.empty:
            df = pd.concat([df, live_df], ignore_index=True)
            print(f"[INFO] Đã gộp thêm {len(live_df)} mẫu thực tế vào tập huấn luyện.")

    os.makedirs(os.path.dirname(settings.AI_DATASET_PATH), exist_ok=True)
    df.to_csv(settings.AI_DATASET_PATH, index=False)

    X = df[["temp", "hum"]]
    y_true = df["label"]

    contamination_rate = round(float((y_true == -1).mean()), 3)
    pipeline = Pipeline(
        steps=[
            ("scaler", StandardScaler()),
            (
                "iso_forest",
                IsolationForest(
                    n_estimators=150,
                    contamination=contamination_rate,
                    random_state=42,
                ),
            ),
        ]
    )

    pipeline.fit(X)
    y_pred = pipeline.predict(X)

    report = classification_report(
        y_true,
        y_pred,
        labels=[1, -1],
        target_names=["Normal (1)", "Anomaly (-1)"],
        digits=4,
    )
    cm = confusion_matrix(y_true, y_pred, labels=[1, -1])

    os.makedirs(os.path.dirname(settings.AI_MODEL_PATH), exist_ok=True)
    joblib.dump(pipeline, settings.AI_MODEL_PATH)

    summary_lines = [
        "=== BÁO CÁO HUẤN LUYỆN MÔ HÌNH AI ISOLATION FOREST (T09) ===",
        f"Tổng số mẫu huấn luyện: {len(df)} (Normal: {(y_true == 1).sum()}, Anomaly: {(y_true == -1).sum()})",
        f"Tỷ lệ nhiễm bất thường (contamination): {contamination_rate}",
        f"Tệp dữ liệu CSV: {settings.AI_DATASET_PATH}",
        f"Tệp mô hình đã lưu: {settings.AI_MODEL_PATH}",
        "",
        "--- Ma trận nhầm lẫn (Hàng: Thực tế [Normal, Anomaly] | Cột: Dự đoán) ---",
        str(cm),
        "",
        "--- Chỉ số đánh giá phân loại ---",
        report,
    ]
    summary_text = "\n".join(summary_lines)
    print(summary_text)
    return summary_text


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Huấn luyện mô hình AI Isolation Forest (T09)")
    parser.add_argument(
        "--collect-seconds",
        type=int,
        default=0,
        help="Số giây thu thập thêm dữ liệu thực tế từ DeviceBridge trước khi train (mặc định: 0)",
    )
    args = parser.parse_args()
    train_and_save(collect_seconds=args.collect_seconds)
