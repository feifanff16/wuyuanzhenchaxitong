"""Platform adapter for the Zhongshan University RBi-RNN recognition algorithm."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any


def _load_shared_units():
    shared_path = Path(__file__).resolve().parents[1] / "shared" / "units.py"
    spec = importlib.util.spec_from_file_location("_shared_units", shared_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["_shared_units"] = module
    spec.loader.exec_module(module)
    return module


_UNITS = _load_shared_units()


def _load_label_helpers():
    shared_path = Path(__file__).resolve().parents[1] / "shared" / "radar_library_labels.py"
    spec = importlib.util.spec_from_file_location("_radar_library_labels_zhongshan", shared_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["_radar_library_labels_zhongshan"] = module
    spec.loader.exec_module(module)
    return module


_LABELS = _load_label_helpers()

import numpy as np
import pandas as pd


OUTPUT_COLUMNS = [
    "emitter_cluster_id",
    "predicted_radar_id",
    "raw_class_index",
    "raw_algorithm_label",
    "is_unknown",
    "radar_type",
    "work_mode",
    "frequency_range_MHz",
    "pw_range_us",
    "pri_feature",
    "doa_range_deg",
    "confidence",
    "matched_target_id",
]

RADAR_LABEL_NAMES = {
    0: "DZKD-地基1",
    1: "DZKD-地基2",
    2: "DZKD-地基3",
    3: "DZKD-舰载1",
    4: "DZKD-舰载2",
    5: "DZKD-舰载3",
    6: "DZKD-舰载4",
    7: "DZKD-舰载5",
    8: "DZKD-舰载6",
    9: "DZKD-机载1",
    10: "DZKD-机载2",
    11: "DZKD-机载3",
    12: "DZKD-机载4",
    13: "DZKD-机载5",
    14: "DZKD-机载6",
    15: "DZKD-机载7",
    16: "DZKD-地基4",
    17: "DZKD-地基5",
    18: "DZKD-地基6",
}


def _to_float(values: pd.Series) -> pd.Series:
    return pd.to_numeric(values, errors="coerce").replace([np.inf, -np.inf], np.nan)


def _range_text(values: pd.Series, precision: int = 3) -> str:
    numeric = _to_float(values).dropna()
    if numeric.empty:
        return ""
    return f"{numeric.min():.{precision}f},{numeric.max():.{precision}f}"


def _pri_feature(toa_us: pd.Series) -> str:
    values = _to_float(toa_us).dropna().sort_values()
    if len(values) < 3:
        return "unknown"
    dtoa = values.diff().dropna()
    dtoa = dtoa[dtoa > 0]
    if dtoa.empty:
        return "unknown"
    median = float(dtoa.median())
    cv = float(dtoa.std(ddof=0) / max(abs(median), 1e-12))
    kind = "fixed" if cv < 0.03 else "jitter" if cv < 0.2 else "agile"
    return f"{kind}; median PRI {median:.3f} us"


def _cluster_number(value: Any) -> int:
    text = str(value)
    try:
        return int(float(text))
    except ValueError:
        pass
    digits = "".join(ch for ch in text if ch.isdigit())
    return int(digits or 0)


def _truth_to_radar_ids(values: Any, labels_csv: str | None) -> pd.Series:
    numeric = _to_float(values)
    if numeric.notna().any():
        return numeric.fillna(0).astype(int)
    if not labels_csv:
        return pd.Series(0, index=values.index if hasattr(values, "index") else None)
    by_name: dict[str, int] = {}
    for row in _LABELS.load_radar_library_labels(labels_csv):
        radar_id = int(row["radar_id"])
        by_name[str(row["canonical_name"]).strip()] = radar_id
        by_name[str(row["display_name"]).strip()] = radar_id
    return values.map(lambda value: by_name.get(str(value).strip(), 0)).astype(int)


def _first_column(source: pd.DataFrame, candidates: list[str]) -> str | None:
    normalized = {str(column).strip().lower(): column for column in source.columns}
    for candidate in candidates:
        column = normalized.get(candidate.lower())
        if column is not None:
            return column
    return None


def _prepare_sorted_native(source: pd.DataFrame, labels_csv: str | None = None) -> tuple[pd.DataFrame, bool]:
    toa_col = _first_column(source, ["toa_s", "toa_us", "TOA(s)", "TOA", "toa"])
    rf_col = _first_column(source, ["rf_MHz", "CF(Hz)", "CF", "RF", "rf"])
    pw_col = _first_column(source, ["pw_us", "PW(s)", "PW", "pw"])
    doa_col = _first_column(source, ["doa_deg", "DOA(deg)", "DOA", "doa"])
    pa_col = _first_column(source, ["pa_dBm", "PA", "pa"])
    cluster_col = _first_column(source, ["emitter_cluster_id", "label", "SortLabel", "cluster_id", "ID", "dakd ID", "dzkd ID", "DZKD类型", "型号"])
    truth_col = _first_column(source, ["RadarID", "radar_id", "true_label", "emitter_id", "dakd ID", "dzkd ID", "DZKD类型", "型号"])
    missing = [
        name
        for name, column in {
            "TOA": toa_col,
            "CF/RF": rf_col,
            "PW": pw_col,
            "DOA": doa_col,
            "cluster label": cluster_col,
        }.items()
        if column is None
    ]
    if missing:
        raise ValueError(f"zhongshan recognition input missing columns: {', '.join(missing)}")

    toa = _to_float(source[toa_col])
    toa_seconds = _UNITS.toa_to_seconds(toa, str(toa_col))

    rf = _to_float(source[rf_col])
    cf_mhz = _UNITS.rf_to_mhz(rf, str(rf_col))
    cf_hz = cf_mhz * 1_000_000.0  # 原算法期望 Hz

    pw = _to_float(source[pw_col])
    pw_us = _UNITS.pw_to_us(pw, str(pw_col))
    pw_seconds = pw_us / 1_000_000.0  # 原算法期望秒
    has_truth = truth_col is not None
    truth = source[truth_col] if has_truth else 0
    native = pd.DataFrame(
        {
            "RadarID": _truth_to_radar_ids(truth, labels_csv) if not isinstance(truth, int) else 0,
            "TOA": toa_seconds,
            "DOA": _to_float(source[doa_col]),
            "CF": cf_hz,
            "PW": pw_seconds,
            "PA": _to_float(source[pa_col]) if pa_col else 0.0,
            "label": source[cluster_col].map(_cluster_number).astype(int),
        }
    )
    return native.dropna(subset=["TOA", "DOA", "CF", "PW", "PA", "label"]).reset_index(drop=True), has_truth


def _resolve_path(plugin_dir: Path, value: str | None) -> Path | None:
    if not value:
        return None
    path = Path(value)
    return path if path.is_absolute() else plugin_dir / path


def _resolve_train_data_dir(plugin_dir: Path, value: str | None) -> Path | None:
    configured = _resolve_path(plugin_dir, value or "train_data")
    if configured is not None and configured.exists():
        return configured
    sibling_project = plugin_dir.parents[2] / "中山" / "train_data"
    if sibling_project.exists():
        return sibling_project
    return configured


def _predict_cluster_with_confidence(
    model: Any,
    cluster_data: np.ndarray,
    quant_dtoa: Any,
    quant_rf: Any,
    quant_pw: Any,
    seq_len: int,
    device: str,
) -> tuple[list[int], list[float]]:
    import torch

    n = len(cluster_data)
    toa = cluster_data[:, 0]
    cf = cluster_data[:, 1]
    pw = cluster_data[:, 2]
    segment_predictions: list[int] = []
    segment_confidences: list[float] = []

    for start in range(0, n, seq_len):
        end = min(start + seq_len, n)
        actual_len = end - start
        toa_seg = toa[start:end]
        cf_seg = cf[start:end]
        pw_seg = pw[start:end]

        dtoa = np.zeros(seq_len)
        if actual_len > 1:
            dtoa[1:actual_len] = toa_seg[:-1] - toa_seg[1:]

        dtoa_q = np.zeros(seq_len, dtype=int)
        rf_q = np.zeros(seq_len, dtype=int)
        pw_q = np.zeros(seq_len, dtype=int)
        dtoa_q[:actual_len] = quant_dtoa.transform(np.abs(dtoa[:actual_len]))
        rf_q[:actual_len] = quant_rf.transform(cf_seg)
        pw_q[:actual_len] = quant_pw.transform(pw_seg)

        dtoa_t = torch.from_numpy(dtoa_q).long().unsqueeze(0).to(device)
        rf_t = torch.from_numpy(rf_q).long().unsqueeze(0).to(device)
        pw_t = torch.from_numpy(pw_q).long().unsqueeze(0).to(device)

        with torch.no_grad():
            preds, probs = model.predict(dtoa_t, rf_t, pw_t)
        valid_preds = preds.cpu().numpy()[0][:actual_len]
        valid_probs = probs.cpu().numpy()[0][:actual_len]
        seg_label = Counter(valid_preds.tolist()).most_common(1)[0][0]
        seg_conf = float(valid_probs[:, int(seg_label)].mean()) if len(valid_probs) else 0.0
        segment_predictions.append(int(seg_label))
        segment_confidences.append(seg_conf)

    return segment_predictions, segment_confidences


def _predict(
    native_csv: Path,
    plugin_dir: Path,
    params: dict[str, Any],
    has_truth: bool,
) -> tuple[float | None, list[tuple[Any, ...]], int, list[int]]:
    if str(plugin_dir) not in sys.path:
        sys.path.insert(0, str(plugin_dir))
    try:
        import torch
        from test import load_model_and_quantizers
    except Exception as exc:
        raise RuntimeError("zhongshan_recognition_v1 requires torch, model.py, and test.py dependencies") from exc

    model_path = _resolve_path(plugin_dir, params.get("model_path") or "rbirnn_model.pt")
    train_data_dir = _resolve_train_data_dir(plugin_dir, params.get("train_data_dir"))
    if model_path is None or not model_path.exists():
        raise FileNotFoundError(f"model file not found: {model_path}")
    if train_data_dir is None or not train_data_dir.exists():
        raise FileNotFoundError(f"train_data_dir not found: {train_data_dir}")

    requested_device = str(params.get("device") or "auto").lower()
    if requested_device == "cpu":
        device = "cpu"
    elif requested_device == "cuda":
        device = "cuda" if torch.cuda.is_available() else "cpu"
    else:
        device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cpu":
        try:
            torch.set_num_threads(int(params.get("torch_num_threads", 1)))
        except Exception:
            pass

    model, quant_dtoa, quant_rf, quant_pw, num_classes = load_model_and_quantizers(str(model_path), str(train_data_dir), device)
    labels_csv = params.get("_radar_library_labels_csv")
    if not labels_csv:
        raise ValueError("platform did not provide _radar_library_labels_csv")
    active_label_names = {
        index: RADAR_LABEL_NAMES[index]
        for index in range(int(num_classes))
        if index in RADAR_LABEL_NAMES
    }
    class_radar_ids = _LABELS.validate_indexed_label_names(
        active_label_names,
        int(num_classes),
        labels_csv,
    )
    try:
        data = np.loadtxt(native_csv, delimiter=",", skiprows=1)
    except ValueError:
        return None, [], 0, class_radar_ids
    if data.ndim == 1:
        data = data.reshape(1, -1)
    labels = data[:, 6].astype(int)
    results: list[tuple[Any, ...]] = []
    for cid in sorted(np.unique(labels[labels != 0])):
        cluster = data[labels == cid]
        cluster = cluster[cluster[:, 1].argsort()]
        radar_ids = cluster[:, 0].astype(int)
        true_label = Counter(radar_ids[radar_ids > 0]).most_common(1)[0][0] - 1 if has_truth and np.any(radar_ids > 0) else None
        feature_data = cluster[:, [1, 3, 4]]
        segment_predictions, segment_confidences = _predict_cluster_with_confidence(
            model,
            feature_data,
            quant_dtoa,
            quant_rf,
            quant_pw,
            seq_len=int(params.get("seq_len", 512)),
            device=device,
        )
        predicted = Counter(segment_predictions).most_common(1)[0][0] if segment_predictions else -1
        confidence = float(np.mean([conf for pred, conf in zip(segment_predictions, segment_confidences) if pred == predicted])) if segment_confidences else 0.0
        correct = (predicted == true_label) if true_label is not None else None
        results.append((int(cid), None if true_label is None else int(true_label), int(predicted), int(len(cluster)), int(len(segment_predictions)), correct, confidence))
    scored = [item for item in results if item[5] is not None]
    accuracy = sum(1 for item in scored if item[5]) / len(scored) if scored else None
    return accuracy, results, sum(int(item[4]) for item in results), class_radar_ids


def _pulse_level_accuracy(
    native: pd.DataFrame,
    predictions: list[tuple[Any, ...]],
    class_radar_ids: list[int],
) -> tuple[float | None, int, int]:
    prediction_by_cluster = {int(item[0]): item for item in predictions}
    correct_pulses = 0
    total_pulses = 0
    for label in sorted(native.loc[native["label"] > 0, "label"].unique()):
        group = native[native["label"] == label]
        radar_ids = group["RadarID"].to_numpy(dtype=int)
        valid_truth = radar_ids[radar_ids > 0]
        if valid_truth.size == 0:
            continue
        total_pulses += int(valid_truth.size)
        prediction = prediction_by_cluster.get(int(label))
        if not prediction:
            continue
        pred_label = int(prediction[2])
        if 0 <= pred_label < len(class_radar_ids):
            predicted_radar_id = int(class_radar_ids[pred_label])
            correct_pulses += int(np.sum(valid_truth == predicted_radar_id))
    accuracy = float(correct_pulses / total_pulses) if total_pulses else None
    return accuracy, correct_pulses, total_pulses


def run(config: dict) -> dict:
    input_file = Path(config["input_file"])
    output_dir = Path(config["output_dir"])
    params = dict(config.get("params") or {})
    plugin_dir = Path(__file__).resolve().parent
    algorithm_id = str((config.get("algorithm") or {}).get("algorithm_id") or "zhongshan_recognition_v1")
    result_dir = output_dir
    result_dir.mkdir(parents=True, exist_ok=True)

    labels_csv = params.get("_radar_library_labels_csv")
    if not labels_csv:
        raise ValueError("platform did not provide _radar_library_labels_csv")
    source = pd.read_csv(input_file, encoding="utf-8-sig")
    native, has_truth = _prepare_sorted_native(source, str(labels_csv))
    native_csv = result_dir / f"{algorithm_id}_sorted_native.csv"
    native.to_csv(native_csv, index=False, encoding="utf-8-sig")

    cluster_accuracy, predictions, segment_count, class_radar_ids = _predict(native_csv, plugin_dir, params, has_truth)
    pulse_accuracy, correct_pulses, total_pulses = _pulse_level_accuracy(native, predictions, class_radar_ids)
    # 与平台统一公式对齐：accuracy/recognition_accuracy 使用“按脉冲级真值”准确率。
    # python_4/test.py 的按簇准确率保留为 cluster_recognition_accuracy 诊断字段。
    accuracy = pulse_accuracy
    prediction_by_cluster = {int(item[0]): item for item in predictions}
    rows: list[dict[str, Any]] = []
    for label in sorted(native.loc[native["label"] != 0, "label"].unique()):
        group = native[native["label"] == label]
        prediction = prediction_by_cluster.get(int(label))
        pred_label = int(prediction[2]) if prediction else -1
        confidence = float(prediction[6]) if prediction and prediction[6] is not None else float(params.get("confidence", 0.85))
        valid_prediction = 0 <= pred_label < len(class_radar_ids)
        radar_type = RADAR_LABEL_NAMES[pred_label] if valid_prediction else "Unknown"
        rows.append(
            {
                "emitter_cluster_id": f"EC_{int(label):03d}",
                "predicted_radar_id": class_radar_ids[pred_label] if valid_prediction else "",
                "raw_class_index": pred_label if valid_prediction else "",
                "raw_algorithm_label": radar_type if valid_prediction else "",
                "is_unknown": not valid_prediction,
                "radar_type": radar_type,
                "work_mode": "zhongshan_rbirnn",
                "frequency_range_MHz": _range_text(group["CF"] / 1_000_000.0, 3),
                "pw_range_us": _range_text(group["PW"] * 1_000_000.0, 3),
                "pri_feature": _pri_feature(group["TOA"] * 1_000_000.0),
                "doa_range_deg": _range_text(group["DOA"], 2),
                "confidence": confidence,
                "matched_target_id": "",
            }
        )

    result_df = pd.DataFrame(rows, columns=OUTPUT_COLUMNS)
    output_file = result_dir / f"{algorithm_id}_recognition_result.csv"
    result_df.to_csv(output_file, index=False, encoding="utf-8-sig")
    detail_file = result_dir / f"{algorithm_id}_cluster_predictions.csv"
    pd.DataFrame(
        predictions,
        columns=["cluster_id", "true_label", "predicted_label", "pulse_count", "segment_count", "correct", "confidence"],
    ).to_csv(detail_file, index=False, encoding="utf-8-sig")
    metrics = {
        "emitters_recognized": int((~result_df["is_unknown"]).sum()) if not result_df.empty else 0,
        "accuracy": accuracy,
        "recognition_accuracy": accuracy,
        "recognition_rate": accuracy,
        "correct_pulses": correct_pulses,
        "total_pulses": total_pulses,
        "cluster_recognition_accuracy": cluster_accuracy,
        "correct_emitters": int(sum(1 for item in predictions if item[5] is not None and bool(item[5]))),
        "total_emitters": int(sum(1 for item in predictions if item[5] is not None)),
        "mean_confidence": float(result_df["confidence"].mean()) if not result_df.empty else 0.0,
        "segment_count": int(segment_count),
        "model_path": str(params.get("model_path") or "rbirnn_model.pt"),
    }
    metrics_file = result_dir / f"{algorithm_id}_metrics.json"
    metrics_file.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "output_file": str(output_file),
        "detail_file": str(detail_file),
        "native_input_file": str(native_csv),
        "emitters_recognized": int((~result_df["is_unknown"]).sum()) if not result_df.empty else 0,
        "metrics_file": str(metrics_file),
    }


def _read_platform_config(max_bytes: int = 10 * 1024 * 1024) -> dict[str, Any]:
    """Read one bounded JSON payload from fd 0 for standalone adapter debugging."""
    raw = os.read(0, max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError("stdin JSON payload exceeds 10MiB limit")
    if not raw.strip():
        raise ValueError("stdin JSON payload is empty")
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("stdin JSON payload must be an object")
    return payload


if __name__ == "__main__":
    result = run(_read_platform_config())
    print(json.dumps(result, ensure_ascii=False))
