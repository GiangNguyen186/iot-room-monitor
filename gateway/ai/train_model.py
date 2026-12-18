"""Time-Series AI Training & Honest Holdout Benchmark Pipeline (T09).

Fixes all methodological weaknesses of v1.0.0:
1. Generates chronological continuous multi-room episodes (not shuffled static points)
   + merges real collected episodes when available (`--real-csv` / `--collect-seconds`).
2. Strict episode-grouped Train / Validation / Test split (zero temporal leakage).
3. Trains IsolationForest only on normal operational baselines (semi-supervised novelty detection)
   and tunes contamination/offset on Validation before evaluating once on held-out Test.
4. Benchmarks Time-Series IsolationForest against Static Threshold Baseline and OneClassSVM.
"""

from __future__ import annotations

import argparse
import math
import os
import random
import time
from datetime import datetime
from typing import Any, Dict, List, Tuple

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import OneClassSVM

from gateway.ai.data_collector import collect_serial_episode
from gateway.ai.features import FEATURE_COLUMNS, extract_timeseries_features
from gateway.config import settings


def generate_chronological_episodes(seed: int = 42) -> pd.DataFrame:
    """Build realistic chronological sensor trajectories across normal & fault episodes."""
    rng = random.Random(seed)
    rows: List[Dict[str, Any]] = []

    def add_episode(
        ep_id: str,
        length: int,
        base_t: float,
        base_h: float,
        base_l: int,
        kind: str,
    ) -> None:
        t = base_t
        h = base_h
        l = float(base_l)
        anom_start = rng.randint(max(6, length // 4), max(8, length // 2))
        anom_end = min(length, anom_start + rng.randint(10, 18))

        for step in range(length):
            label = 1
            scenario = "normal"

            if kind == "normal_diurnal":
                target_t = base_t + 1.2 * math.sin(step / 12.0)
                t += (target_t - t) * 0.12 + rng.gauss(0.0, 0.09)
                target_h = base_h - (t - base_t) * 1.5
                h += (target_h - h) * 0.18 + rng.gauss(0.0, 0.35)
                l = max(15.0, min(98.0, base_l + 8.0 * math.sin(step / 10.0) + rng.gauss(0.0, 1.5)))
            elif kind == "normal_fan_cooling":
                # Room drifts slightly warm (~29.4C) then fan cools it gently (-0.18C/step) back to 26.8C
                if step < length // 2:
                    t += 0.08 + rng.gauss(0.0, 0.06)
                else:
                    t = max(25.5, t - 0.16 + rng.gauss(0.0, 0.06))
                h = max(48.0, min(74.0, base_h - (t - base_t) * 1.4 + rng.gauss(0.0, 0.3)))
                l = max(20.0, min(95.0, l + rng.gauss(0.0, 1.2)))
            elif kind == "early_heat_climb":
                if anom_start <= step < anom_end:
                    # Starts below static 30C (e.g., 25.5 -> 29.6) with sharp slope (+0.85C/step)
                    t = min(37.5, t + rng.uniform(0.65, 1.25))
                    h = min(84.0, h + rng.uniform(1.0, 2.2))
                    label = -1
                    scenario = "early_heat_climb"
                else:
                    t += (base_t - t) * 0.25 + rng.gauss(0.0, 0.08)
                    h += (base_h - h) * 0.25 + rng.gauss(0.0, 0.3)
            elif kind == "over_temp":
                if anom_start <= step < anom_end:
                    t = min(41.0, max(31.8, t + rng.uniform(0.5, 1.3)))
                    h = max(32.0, min(75.0, h + rng.uniform(-1.5, 1.0)))
                    label = -1
                    scenario = "over_temp"
                else:
                    t += (base_t - t) * 0.22 + rng.gauss(0.0, 0.08)
                    h += (base_h - h) * 0.22 + rng.gauss(0.0, 0.35)
            elif kind == "humid_surge":
                if anom_start <= step < anom_end:
                    t = min(34.5, t + rng.uniform(0.15, 0.45))
                    h = min(96.0, max(83.0, h + rng.uniform(3.5, 6.5)))
                    label = -1
                    scenario = "humid_surge"
                else:
                    t += (base_t - t) * 0.20 + rng.gauss(0.0, 0.08)
                    h += (base_h - h) * 0.25 + rng.gauss(0.0, 0.35)
            elif kind == "dry_chill":
                if anom_start <= step < anom_end:
                    t = rng.uniform(15.0, 19.2)
                    h = rng.uniform(22.0, 34.0)
                    label = -1
                    scenario = "dry_chill"
                else:
                    t += (base_t - t) * 0.25 + rng.gauss(0.0, 0.08)
                    h += (base_h - h) * 0.25 + rng.gauss(0.0, 0.3)

            rows.append(
                {
                    "episode_id": ep_id,
                    "seq_idx": step,
                    "temp": round(float(t), 2),
                    "hum": round(float(h), 2),
                    "light": int(round(max(0.0, min(100.0, l)))),
                    "label": label,
                    "scenario": scenario,
                    "origin": "chronological_sim",
                }
            )

    # 18 Normal episodes across rooms & times + 12 Fault/Anomaly episodes
    for i in range(12):
        add_episode(f"ep_norm_{i}", 55, 26.0 + (i % 4) * 0.8, 58.0 + (i % 3) * 3.0, 45 + (i % 5) * 9, "normal_diurnal")
    for i in range(6):
        add_episode(f"ep_cool_{i}", 45, 28.0, 61.0, 65, "normal_fan_cooling")

    fault_kinds = ["early_heat_climb", "over_temp", "humid_surge", "dry_chill"]
    for i in range(12):
        fk = fault_kinds[i % len(fault_kinds)]
        start_t = 25.0 if fk == "early_heat_climb" else 27.6
        add_episode(f"ep_fault_{i}_{fk}", 45, start_t, 61.0, 60, fk)

    return pd.DataFrame(rows)


def _split_episodes(df: pd.DataFrame, seed: int = 42) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Deterministic stratified split by episode_id (60% train / 20% val / 20% test)."""
    rng = random.Random(seed)
    ep_meta = df.groupby("episode_id")["label"].min().to_dict()
    norm_eps = [ep for ep, min_lbl in ep_meta.items() if min_lbl == 1]
    anom_eps = [ep for ep, min_lbl in ep_meta.items() if min_lbl == -1]
    rng.shuffle(norm_eps)
    rng.shuffle(anom_eps)

    def slice_3(eps: List[str]) -> Tuple[List[str], List[str], List[str]]:
        n = len(eps)
        n_tr = max(1, int(round(n * 0.6)))
        n_va = max(1, int(round(n * 0.2)))
        return eps[:n_tr], eps[n_tr : n_tr + n_va], eps[n_tr + n_va :]

    tr_n, va_n, te_n = slice_3(norm_eps)
    tr_a, va_a, te_a = slice_3(anom_eps)

    train_ids = set(tr_n + tr_a)
    val_ids = set(va_n + va_a)
    test_ids = set(te_n + te_a)

    return (
        df[df["episode_id"].isin(train_ids)].reset_index(drop=True),
        df[df["episode_id"].isin(val_ids)].reset_index(drop=True),
        df[df["episode_id"].isin(test_ids)].reset_index(drop=True),
    )


def _static_baseline_predict(df: pd.DataFrame) -> np.ndarray:
    """Traditional threshold rules without ML/time-series derivatives."""
    is_anom = (df["temp"] >= settings.TEMP_HIGH_THRESHOLD) | (df["hum"] >= 82.0) | (df["temp"] <= 19.5)
    return np.where(is_anom, -1, 1)


def _eval_binary_metrics(y_true: np.ndarray, y_pred: np.ndarray, anom_scores: Optional[np.ndarray] = None) -> Dict[str, Any]:
    y_true_bin = (y_true == -1).astype(int)
    y_pred_bin = (y_pred == -1).astype(int)
    cm = confusion_matrix(y_true, y_pred, labels=[1, -1])
    tn, fp = int(cm[0, 0]), int(cm[0, 1])
    fpr = round(fp / max(1, tn + fp), 4)
    auc = round(float(roc_auc_score(y_true_bin, anom_scores)), 4) if anom_scores is not None else None
    return {
        "accuracy": round(float(accuracy_score(y_true_bin, y_pred_bin)), 4),
        "precision": round(float(precision_score(y_true_bin, y_pred_bin, zero_division=0)), 4),
        "recall": round(float(recall_score(y_true_bin, y_pred_bin, zero_division=0)), 4),
        "f1": round(float(f1_score(y_true_bin, y_pred_bin, zero_division=0)), 4),
        "fpr": fpr,
        "roc_auc": auc,
        "confusion_matrix": cm.tolist(),
    }


def train_and_save(
    collect_seconds: int = 0,
    real_csv: str = "",
    report_path: str = "",
    seed: int = 42,
) -> str:
    df = generate_chronological_episodes(seed=seed)

    if real_csv and os.path.exists(real_csv):
        ext_df = pd.read_csv(real_csv)
        if not ext_df.empty and {"temp", "hum", "label"}.issubset(ext_df.columns):
            if "episode_id" not in ext_df.columns:
                ext_df["episode_id"] = "real_csv_ep"
            if "light" not in ext_df.columns:
                ext_df["light"] = 60
            if "seq_idx" not in ext_df.columns:
                ext_df["seq_idx"] = np.arange(len(ext_df))
            if "scenario" not in ext_df.columns:
                ext_df["scenario"] = "real_capture"
            if "origin" not in ext_df.columns:
                ext_df["origin"] = "real_csv"
            df = pd.concat([df, ext_df[df.columns]], ignore_index=True)

    if collect_seconds > 0:
        live_df = collect_serial_episode(
            duration_sec=collect_seconds,
            label=1,
            scenario="live_normal",
            use_mock=settings.USE_MOCK_DEVICE,
        )
        if not live_df.empty:
            df = pd.concat([df, live_df[df.columns]], ignore_index=True)

    os.makedirs(os.path.dirname(settings.AI_DATASET_PATH), exist_ok=True)
    df.to_csv(settings.AI_DATASET_PATH, index=False)

    train_df, val_df, test_df = _split_episodes(df, seed=seed)
    X_train_full = extract_timeseries_features(train_df)
    # Semi-supervised fit strictly on Normal baseline rows of training episodes!
    X_train_normal = X_train_full[train_df["label"].values == 1]

    X_val = extract_timeseries_features(val_df)
    y_val = val_df["label"].values

    X_test = extract_timeseries_features(test_df)
    y_test = test_df["label"].values

    # Tune contamination & score threshold strictly on Validation split
    best_f1 = -1.0
    best_cfg: Tuple[float, float] = (0.04, 0.0)
    best_pipe = None
    for contam in (0.02, 0.035, 0.05, 0.07):
        cand = Pipeline(
            [
                ("scaler", StandardScaler()),
                (
                    "iso_forest",
                    IsolationForest(
                        n_estimators=200,
                        contamination=contam,
                        random_state=seed,
                    ),
                ),
            ]
        )
        cand.fit(X_train_normal)
        val_dec = cand.decision_function(X_val)
        for thresh in (-0.04, -0.02, 0.0, 0.02):
            val_pred = np.where(val_dec < thresh, -1, 1)
            score = f1_score((y_val == -1).astype(int), (val_pred == -1).astype(int), zero_division=0)
            if score > best_f1:
                best_f1 = score
                best_cfg = (contam, thresh)
                best_pipe = cand

    assert best_pipe is not None
    chosen_contam, decision_offset = best_cfg

    # Measure inference timing & Evaluate strictly on Independent Test episodes
    t0 = time.perf_counter()
    test_dec = best_pipe.decision_function(X_test)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    per_sample_ms = round(elapsed_ms / max(1, len(X_test)), 4)

    test_pred_if = np.where(test_dec < decision_offset, -1, 1)
    test_anom_scores = np.clip(0.5 - (test_dec - decision_offset), 0.0, 1.0)
    if_metrics = _eval_binary_metrics(y_test, test_pred_if, test_anom_scores)

    # Benchmark Comparison 1: Static Threshold Rule Baseline
    static_pred = _static_baseline_predict(test_df)
    static_metrics = _eval_binary_metrics(y_test, static_pred)

    # Benchmark Comparison 2: One-Class SVM (RBF)
    ocsvm = Pipeline([("scaler", StandardScaler()), ("svm", OneClassSVM(nu=0.05, gamma="scale"))])
    ocsvm.fit(X_train_normal)
    svm_dec = ocsvm.decision_function(X_test)
    svm_pred = ocsvm.predict(X_test)
    svm_metrics = _eval_binary_metrics(y_test, svm_pred, np.clip(0.5 - svm_dec, 0.0, 1.0))

    # Save versioned model bundle
    bundle = {
        "version": "2.0.0",
        "trained_at": datetime.now().isoformat(timespec="seconds"),
        "feature_columns": FEATURE_COLUMNS,
        "pipeline": best_pipe,
        "decision_offset": float(decision_offset),
        "contamination": float(chosen_contam),
        "test_metrics": if_metrics,
        "comparison": {
            "isolation_forest_ts": if_metrics,
            "static_threshold": static_metrics,
            "one_class_svm": svm_metrics,
        },
    }
    os.makedirs(os.path.dirname(settings.AI_MODEL_PATH), exist_ok=True)
    joblib.dump(bundle, settings.AI_MODEL_PATH)

    cls_rep = classification_report(
        y_test,
        test_pred_if,
        labels=[1, -1],
        target_names=["Normal (1)", "Anomaly (-1)"],
        digits=4,
        zero_division=0,
    )

    lines = [
        "=== BÁO CÁO HUẤN LUYỆN MÔ HÌNH AI TIME-SERIES ISOLATION FOREST v2.0 (T09) ===",
        f"Features ({len(FEATURE_COLUMNS)}): {', '.join(FEATURE_COLUMNS)}",
        f"Total dataset samples: {len(df)} across {df['episode_id'].nunique()} independent episodes",
        f"Train (Normal-only fit): {len(X_train_normal)} | Val: {len(val_df)} | Held-out Test: {len(test_df)}",
        f"Tuned parameters on Val: contamination={chosen_contam}, decision_offset={decision_offset:+.3f}",
        f"Avg batch inference time: {per_sample_ms:.4f} ms/sample",
        "",
        "--- Held-out Test Benchmark Comparison ---",
        f"1. Isolation Forest (6-feat TS) : F1={if_metrics['f1']:.4f} | Prec={if_metrics['precision']:.4f} | Rec={if_metrics['recall']:.4f} | ROC-AUC={if_metrics['roc_auc']:.4f} | FPR={if_metrics['fpr']:.4f}",
        f"2. One-Class SVM (6-feat TS)    : F1={svm_metrics['f1']:.4f} | Prec={svm_metrics['precision']:.4f} | Rec={svm_metrics['recall']:.4f} | ROC-AUC={svm_metrics['roc_auc']:.4f} | FPR={svm_metrics['fpr']:.4f}",
        f"3. Static Threshold Baseline    : F1={static_metrics['f1']:.4f} | Prec={static_metrics['precision']:.4f} | Rec={static_metrics['recall']:.4f} | FPR={static_metrics['fpr']:.4f}",
        "",
        "--- Held-out Test Confusion Matrix [[TN, FP], [FN, TP]] (IF) ---",
        str(np.array(if_metrics["confusion_matrix"])),
        "",
        "--- Held-out Test Classification Report (IF) ---",
        cls_rep,
    ]
    report_txt = "\n".join(lines)
    target_report = report_path or os.path.join(
        settings.BASE_DIR, "..", "docs", "evidence", "T09_ai_train_metrics.txt"
    )
    os.makedirs(os.path.dirname(os.path.abspath(target_report)), exist_ok=True)
    with open(target_report, "w", encoding="utf-8") as f:
        f.write(report_txt)

    print(report_txt)
    return report_txt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Train Time-Series Isolation Forest v2.0 (T09)")
    parser.add_argument("--collect-seconds", type=int, default=0, help="Capture real telemetry for N seconds before training")
    parser.add_argument("--real-csv", type=str, default="", help="Optional CSV of real captured episodes to merge")
    parser.add_argument("--report-path", type=str, default="", help="Path to write evaluation report")
    args = parser.parse_args()
    train_and_save(
        collect_seconds=args.collect_seconds,
        real_csv=args.real_csv,
        report_path=args.report_path,
    )
