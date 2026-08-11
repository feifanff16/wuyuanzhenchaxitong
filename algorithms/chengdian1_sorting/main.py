"""Platform adapter for the chengdian1 sorting algorithm."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


def _load_shared_units():
    """加载 algorithms/shared/units.py（单位归一化 helper）。"""
    shared_path = Path(__file__).resolve().parents[1] / "shared" / "units.py"
    spec = importlib.util.spec_from_file_location("_shared_units", shared_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_UNITS = _load_shared_units()


OUTPUT_COLUMNS = [
    "pulse_index",
    "toa_s",
    "rf_MHz",
    "pw_us",
    "pa_dBm",
    "doa_deg",
    "emitter_cluster_id",
    "confidence",
]
# 真值列：当输入数据集含 RadarID 时透传到输出，供平台层计算统一分选准确率（todo #2）。
TRUTH_OUTPUT_COLUMN = "RadarID"


def _to_float(values: pd.Series) -> pd.Series:
    return pd.to_numeric(values, errors="coerce").replace([np.inf, -np.inf], np.nan)


def _first_column(df: pd.DataFrame, candidates: list[str]) -> str | None:
    normalized = {str(column).strip().lower(): column for column in df.columns}
    for candidate in candidates:
        column = normalized.get(candidate.lower())
        if column is not None:
            return column
    return None


def _existing_variant_path(base: Path, variants: list[str]) -> Path:
    for suffix in variants:
        candidate = base.with_name(base.stem + suffix)
        if candidate.exists():
            return candidate
    return base.with_name(base.stem + variants[0])


def _prepare_algorithm_input(input_file: Path, output_dir: Path) -> tuple[Path, pd.DataFrame, pd.Series | None]:
    source = pd.read_csv(input_file, encoding="utf-8-sig")
    toa_col = _first_column(source, ["toa_s", "TOA", "toa", "toa_us"])
    cf_col = _first_column(source, ["CF", "RF", "rf_MHz", "rf"])
    doa_col = _first_column(source, ["DOA", "doa_deg", "doa"])
    pw_col = _first_column(source, ["PW", "pw_us", "pw"])
    pa_col = _first_column(source, ["PA", "pa_dBm", "pa"])
    truth_col = _first_column(source, ["RadarID", "radar_id", "true_label", "emitter_id"])
    missing = [
        name
        for name, column in {"TOA": toa_col, "CF/RF": cf_col, "DOA": doa_col, "PW": pw_col}.items()
        if column is None
    ]
    if missing:
        raise ValueError(f"chengdian1 sorting input missing columns: {', '.join(missing)}")

    toa = _to_float(source[toa_col])
    cf = _to_float(source[cf_col])
    pw = _to_float(source[pw_col])

    # 单位归一化统一走 shared/units.py，避免各算法阈值/系数不一致
    toa_seconds = _UNITS.toa_to_seconds(toa, str(toa_col))
    cf_mhz = _UNITS.rf_to_mhz(cf, str(cf_col))
    pw_us = _UNITS.pw_to_us(pw, str(pw_col))

    prepared = pd.DataFrame(
        {
            "RadarID": _to_float(source[truth_col]).fillna(0).astype(int) if truth_col else 0,
            "TOA": toa_seconds,
            "DOA": _to_float(source[doa_col]),
            "CF": cf_mhz,
            "PW": pw_us,
            "PA": _to_float(source[pa_col]) if pa_col else 0.0,
        }
    )
    prepared = prepared.dropna(subset=["TOA", "DOA", "CF", "PW", "PA"]).reset_index(drop=True)
    prepared_path = output_dir / "chengdian1_sorting_v1_input.csv"
    prepared.to_csv(prepared_path, index=False, encoding="utf-8-sig")
    truth = prepared["RadarID"].copy() if truth_col else None
    return prepared_path, prepared, truth


def _connect_args(params: dict[str, Any]) -> list[Any]:
    return [
        params.get("pri_min", 0),
        params.get("pri_max", 1000),
        params.get("theta", 0.2),
        params.get("block_combine_num", 2),
        params.get("con_num", 2),
        params.get("pulse_num_thr", 20),
        params.get("space", 2000),
        params.get("jit_num", 1),
        "MergeDOA",
        params.get("merge_doa", 0.3),
        "MergePRI",
        params.get("merge_pri", 0.05),
        "Overlap",
        params.get("overlap", 0.25),
        "PlotResults",
        "false",
        "PlotVisible",
        "false",
        "ShowConnectOutput",
        "false",
    ]


def _evaluate(truth: pd.Series | None, labels: np.ndarray) -> dict[str, Any]:
    if truth is None:
        return {}
    y_true = pd.to_numeric(truth, errors="coerce").to_numpy()
    valid = np.isfinite(y_true)
    if not valid.any() or np.unique(y_true[valid]).size <= 1:
        return {}
    y_true = y_true[valid].astype(int)
    y_pred = labels[valid].astype(int)
    from scipy.optimize import linear_sum_assignment
    from sklearn.metrics import adjusted_rand_score, normalized_mutual_info_score
    from sklearn.metrics.cluster import contingency_matrix

    matrix = contingency_matrix(y_true, y_pred)
    row_ind, col_ind = linear_sum_assignment(matrix.max() - matrix)
    sorting_rate = float(matrix[row_ind, col_ind].sum() / matrix.sum())
    return {
        "sorting_rate": sorting_rate,
        "assignment_accuracy": sorting_rate,
        "nmi": float(normalized_mutual_info_score(y_true, y_pred)),
        "ari": float(adjusted_rand_score(y_true, y_pred)),
        "true_cluster_count": int(np.unique(y_true).size),
        "pred_cluster_count": int(np.unique(y_pred).size),
    }


def _native_accuracy_metrics(prepared_path: Path, total_rows: int) -> dict[str, Any]:
    accuracy_file = _existing_variant_path(prepared_path, ["_balanced_accuracy.csv", "_untitled_accuracy.csv"])
    if not accuracy_file.exists():
        return {}
    report = pd.read_csv(accuracy_file, encoding="utf-8-sig")
    required = {"LabelPulses", "CorrectPulses", "LabelAccuracyPercent"}
    if report.empty or not required.issubset(report.columns):
        return {}
    label_pulses = _to_float(report["LabelPulses"]).fillna(0)
    correct_pulses = _to_float(report["CorrectPulses"]).fillna(0)
    label_accuracy = _to_float(report["LabelAccuracyPercent"]).dropna()
    classified = int(label_pulses.sum())
    correct = int(correct_pulses.sum())
    average_accuracy = float(label_accuracy.mean() / 100.0) if not label_accuracy.empty else 0.0
    return {
        # The native algorithm calls this "Average sorting accuracy"; this is
        # the value shown in the chengdian1 UI's sorting-accuracy field.
        "accuracy": average_accuracy,
        "average_sorting_accuracy": average_accuracy,
        "classified_accuracy": float(correct / classified) if classified else 0.0,
        "overall_accuracy": float(correct / total_rows) if total_rows else 0.0,
        "classified_pulses": classified,
        "correct_pulses": correct,
        "missed_pulses": max(0, int(total_rows) - classified),
    }


def _write_platform_output(native: pd.DataFrame, labels: np.ndarray, output_file: Path, confidence: float) -> int:
    result = pd.DataFrame(
        {
            "pulse_index": np.arange(len(native), dtype=np.int64),
            "toa_s": _to_float(native["TOA"]),
            "rf_MHz": _to_float(native["CF"]),
            "pw_us": _to_float(native["PW"]),
            "pa_dBm": _to_float(native["PA"]),
            "doa_deg": _to_float(native["DOA"]),
            "emitter_cluster_id": [f"EC_{int(value):03d}" if int(value) > 0 else "EC_000" for value in labels],
            "confidence": max(0.0, min(float(confidence), 1.0)),
        }
    )
    columns = list(OUTPUT_COLUMNS)
    if "RadarID" in native.columns:
        radar_id = pd.to_numeric(native["RadarID"], errors="coerce").fillna(0).astype(int)
        if int(radar_id.abs().sum()) > 0:
            result[TRUTH_OUTPUT_COLUMN] = radar_id.values
            columns.append(TRUTH_OUTPUT_COLUMN)
    result.loc[:, columns].to_csv(output_file, index=False, encoding="utf-8-sig")
    return int(result.loc[result["emitter_cluster_id"] != "EC_000", "emitter_cluster_id"].nunique())


def configure_mpl_config_dir(config: dict) -> Path:
    injected = os.environ.get("MPLCONFIGDIR")
    if injected:
        return Path(injected)
    storage_root = config.get("storage_root") or os.environ.get("PDW_RECON_STORAGE_ROOT")
    if not storage_root:
        raise ValueError("MPLCONFIGDIR is not set; config['storage_root'] or PDW_RECON_STORAGE_ROOT is required")
    cache_dir = Path(storage_root) / "cache" / "matplotlib"
    cache_dir.mkdir(parents=True, exist_ok=True)
    os.environ["MPLCONFIGDIR"] = str(cache_dir)
    return cache_dir


def run(config: dict) -> dict:
    configure_mpl_config_dir(config)
    plugin_dir = Path(__file__).resolve().parent
    if str(plugin_dir) not in sys.path:
        sys.path.insert(0, str(plugin_dir))
    from ceshi_sorting_only import ceshi_with_recognition

    input_file = Path(config["input_file"])
    output_dir = Path(config["output_dir"])
    params = dict(config.get("params") or {})
    algorithm_id = str((config.get("algorithm") or {}).get("algorithm_id") or "chengdian1_sorting_v1")

    # 空 CSV 防护
    source = pd.read_csv(input_file, encoding="utf-8-sig", nrows=1)
    if source.empty:
        raise ValueError("输入 CSV 无数据行，请检查文件内容")

    result_dir = output_dir
    result_dir.mkdir(parents=True, exist_ok=True)

    prepared_path, native, truth = _prepare_algorithm_input(input_file, result_dir)
    labels, groups, features, pieces = ceshi_with_recognition(prepared_path, *_connect_args(params))
    labels = np.asarray(labels, dtype=np.int32)
    output_file = result_dir / f"{algorithm_id}_sorting_result.csv"
    clusters_found = _write_platform_output(native, labels, output_file, float(params.get("confidence", 0.85)))
    metrics = {
        "rows": int(len(native)),
        "clusters_found": clusters_found,
        "cluster_count": clusters_found,
        "group_count": int(len(groups)),
        "feature_count": int(len(features)),
        "fragment_count": int(len(pieces)),
        "confidence": float(params.get("confidence", 0.85)),
    }
    metrics.update(_evaluate(truth, labels))
    metrics.update(_native_accuracy_metrics(prepared_path, len(native)))
    metrics_file = result_dir / f"{algorithm_id}_metrics.json"
    metrics_file.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "output_file": str(output_file),
        "native_output_file": str(
            _existing_variant_path(prepared_path, ["_balanced_with_labels.csv", "_untitled_with_labels.csv"])
        ),
        "clusters_found": clusters_found,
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
