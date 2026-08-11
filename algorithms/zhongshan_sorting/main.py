"""Platform adapter for the Zhongshan University pulse sorting algorithm."""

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
# 无真值时该列不出现，不影响算法逻辑。
TRUTH_OUTPUT_COLUMN = "RadarID"

DEFAULT_PW_NOISE_THRESHOLD_S = 0.0
DEFAULT_OUTPUT_CONFIDENCE = 0.9


def _to_float(values: pd.Series) -> pd.Series:
    return pd.to_numeric(values, errors="coerce").replace([np.inf, -np.inf], np.nan)


def _remap_cluster_labels(labels: Any) -> np.ndarray:
    """Remap algorithm-internal positive cluster labels to dense 1..N labels.

    The Zhongshan clustering pipeline can produce sparse internal ids such as
    0, 2, 5, 9.  Platform output reserves 0 for noise/unclustered pulses and
    displays all positive clusters as EC_001, EC_002, ...
    """
    source = np.asarray(labels)
    remapped = np.zeros(source.shape, dtype=np.int32)
    positive: list[int] = []
    for value in source.reshape(-1):
        try:
            numeric = int(float(value))
        except (TypeError, ValueError):
            continue
        if numeric > 0:
            positive.append(numeric)
    positive = sorted(set(positive))
    mapping = {old: index + 1 for index, old in enumerate(positive)}
    flat_source = source.reshape(-1)
    flat_target = remapped.reshape(-1)
    for index, value in enumerate(flat_source):
        try:
            numeric = int(float(value))
        except (TypeError, ValueError):
            continue
        flat_target[index] = mapping.get(numeric, 0)
    return remapped


def _first_column(df: pd.DataFrame, candidates: list[str]) -> str | None:
    normalized = {str(column).strip().lower(): column for column in df.columns}
    for candidate in candidates:
        column = normalized.get(candidate.lower())
        if column is not None:
            return column
    return None


def _prepare_native_frame(input_file: Path) -> tuple[pd.DataFrame, pd.Series | None]:
    # 尝试多种编码（输入数据可能来自不同来源，编码不统一）
    for encoding in ("utf-8-sig", "gb18030", "gbk", "utf-8"):
        try:
            source = pd.read_csv(input_file, encoding=encoding)
            break
        except (UnicodeDecodeError, UnicodeError):
            continue
    else:
        raise ValueError(f"无法解码输入文件 {input_file}（尝试过 utf-8-sig, gb18030, gbk, utf-8）")
    toa_col = _first_column(source, ["toa_s", "TOA", "toa", "toa_us", "TOA(s)"])
    doa_col = _first_column(source, ["DOA", "doa_deg", "doa", "DOA(deg)"])
    rf_col = _first_column(source, ["CF", "RF", "rf_MHz", "rf", "CF(Hz)"])
    pw_col = _first_column(source, ["PW", "pw_us", "pw", "PW(s)"])
    pa_col = _first_column(source, ["PA", "pa_dBm", "pa"])
    truth_col = _first_column(source, ["RadarID", "radar_id", "true_label", "emitter_id"])
    missing = [
        name
        for name, column in {"TOA": toa_col, "DOA": doa_col, "CF/RF": rf_col, "PW": pw_col}.items()
        if column is None
    ]
    if missing:
        raise ValueError(f"zhongshan sorting input missing columns: {', '.join(missing)}")

    toa = _to_float(source[toa_col])
    toa_s = _UNITS.toa_to_seconds(toa, str(toa_col))

    rf = _to_float(source[rf_col])
    cf_mhz = _UNITS.rf_to_mhz(rf, str(rf_col))

    pw = _to_float(source[pw_col])
    pw_us = _UNITS.pw_to_us(pw, str(pw_col))

    # 定位型号名映射列（供平台统一识别准确率使用）
    dzkd_col = _first_column(source, ["dzkdgl ID", "dzkd_id", "dzkd ID", "model_name", "radar_model"])
    native = pd.DataFrame(
        {
            "RadarID": _to_float(source[truth_col]).fillna(0).astype(int) if truth_col else 0,
            "TOA": toa_s,
            "DOA": _to_float(source[doa_col]),
            "CF": cf_mhz,
            "PW": pw_us,
            "PA": _to_float(source[pa_col]) if pa_col else 0.0,
        }
    )
    if dzkd_col:
        native["dzkdgl ID"] = source[dzkd_col].astype(str)
    native = native.dropna(subset=["TOA", "DOA", "CF", "PW", "PA"]).reset_index(drop=True)
    truth = native["RadarID"].copy() if truth_col else None
    return native, truth


def _run_zhongshan(native: pd.DataFrame, params: dict[str, Any]) -> tuple[np.ndarray, float, np.ndarray | None, Any]:
    plugin_dir = Path(__file__).resolve().parent
    if str(plugin_dir) not in sys.path:
        sys.path.insert(0, str(plugin_dir))
    try:
        from radar_clustering import (
            Clique_Refine,
            Clique_main2,
            ClusterFeatureStat,
            MergeCluster,
            SortAccuracy,
            data_cluster_blending,
        )
    except Exception as exc:
        raise RuntimeError(
            "zhongshan_sorting_v1 requires radar_clustering.py and its dependencies in algorithms/zhongshan_sorting"
        ) from exc

    data = native[["RadarID", "TOA", "DOA", "CF", "PW", "PA"]].to_numpy(dtype=float).copy()
    data[:, 3] *= 1e6
    data[:, 4] *= 1e-6
    data = np.column_stack([data, np.zeros(data.shape[0], dtype=int), np.ones(data.shape[0], dtype=int)])

    pw_threshold = DEFAULT_PW_NOISE_THRESHOLD_S
    data[data[:, 4] < pw_threshold, 7] = 0

    valid_idx = data[:, 7] != 0
    factor_chosen = [2, 3, 4]
    default_res_fix = [5e-2, 0, 2, 50e6, 5e-6, 2]
    denoise_label = Clique_main2(
        data[valid_idx][:, factor_chosen],
        [default_res_fix[i] for i in factor_chosen],
        gate=params.get("denoise_gate", 1),
        thr1_f=params.get("denoise_thr1_f", 1),
    )
    valid_pos = np.where(valid_idx)[0]
    data[valid_pos[np.asarray(denoise_label) == 0], 7] = 0

    valid_idx = data[:, 7] != 0
    # 主聚类阶段 default_res 对齐 python_4/main4.py / 原始中山主流程：
    # TOA(s)=5e-2, DOA(°)=1, RF(Hz)=1e6, PW(s)=1e-6, PA=100。
    # 第 2 位为原算法保留维度，保持 0。
    default_res = [
        float(params.get("main_cluster_toa_res_s", 5e-2)),
        0,
        float(params.get("main_cluster_doa_res_deg", 1)),
        float(params.get("main_cluster_rf_res_hz", 1e6)),
        float(params.get("main_cluster_pw_res_s", 1e-6)),
        float(params.get("main_cluster_pa_res", 100)),
    ]
    cluster_label = Clique_main2(
        data[valid_idx][:, factor_chosen],
        [default_res[i] for i in factor_chosen],
        gate=params.get("cluster_gate", 1),
        thr1_f=params.get("cluster_thr1_f", 1),
    )
    data[np.where(valid_idx)[0], 7] = cluster_label
    data = Clique_Refine(data, default_res)
    cluster_feature = ClusterFeatureStat(data)
    data = data_cluster_blending(data)
    cluster_feature = ClusterFeatureStat(data)
    data = MergeCluster(data, cluster_feature)
    accuracy, confusion_matrix, map_label = SortAccuracy(data)
    return data[:, 7].astype(int), float(accuracy), confusion_matrix, map_label


def _evaluate(truth: pd.Series | None, labels: np.ndarray) -> dict[str, Any]:
    if truth is None:
        return {}
    y_true = pd.to_numeric(truth, errors="coerce").to_numpy()
    valid = np.isfinite(y_true)
    if not valid.any() or np.unique(y_true[valid]).size <= 1:
        return {}
    try:
        from scipy.optimize import linear_sum_assignment
        from sklearn.metrics import adjusted_rand_score, normalized_mutual_info_score
        from sklearn.metrics.cluster import contingency_matrix
    except Exception:
        return {}
    y_true = y_true[valid].astype(int)
    y_pred = labels[valid].astype(int)
    matrix = contingency_matrix(y_true, y_pred)
    row_ind, col_ind = linear_sum_assignment(matrix.max() - matrix)
    sorting_rate = float(matrix[row_ind, col_ind].sum() / matrix.sum())
    return {
        "assignment_accuracy": sorting_rate,
        "nmi": float(normalized_mutual_info_score(y_true, y_pred)),
        "ari": float(adjusted_rand_score(y_true, y_pred)),
        "true_cluster_count": int(np.unique(y_true).size),
        "pred_cluster_count": int(np.unique(y_pred).size),
    }


def _write_output(native: pd.DataFrame, labels: np.ndarray, output_file: Path, confidence: float) -> int:
    display_labels = _remap_cluster_labels(labels)
    result = pd.DataFrame(
        {
            "pulse_index": np.arange(len(native), dtype=np.int64),
            "toa_s": _to_float(native["TOA"]),
            "rf_MHz": _to_float(native["CF"]),
            "pw_us": _to_float(native["PW"]),
            "pa_dBm": _to_float(native["PA"]),
            "doa_deg": _to_float(native["DOA"]),
            "emitter_cluster_id": [f"EC_{int(value):03d}" if int(value) > 0 else "EC_000" for value in display_labels],
            "confidence": max(0.0, min(float(confidence), 1.0)),
        }
    )
    # 透传真值列和型号名映射列（供平台层计算统一识别准确率）
    columns = list(OUTPUT_COLUMNS)
    if "RadarID" in native.columns:
        radar_id = pd.to_numeric(native["RadarID"], errors="coerce").fillna(0).astype(int)
        if int(radar_id.abs().sum()) > 0:
            result["RadarID"] = radar_id.values
            columns.append("RadarID")
    # 透传型号名映射列（dzkdgl ID / dzkd_id），供平台统一识别准确率匹配
    for candidate in ("dzkdgl ID", "dzkd_id", "dzkd ID"):
        if candidate in native.columns:
            result["dzkd_id"] = native[candidate].astype(str).values
            columns.append("dzkd_id")
            break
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
    input_file = Path(config["input_file"])
    output_dir = Path(config["output_dir"])
    params = dict(config.get("params") or {})
    algorithm_id = str((config.get("algorithm") or {}).get("algorithm_id") or "zhongshan_sorting_v1")

    # 空 CSV 防护
    source = pd.read_csv(input_file, encoding="utf-8-sig", nrows=1)
    if source.empty:
        raise ValueError("输入 CSV 无数据行，请检查文件内容")

    result_dir = output_dir
    result_dir.mkdir(parents=True, exist_ok=True)

    native, truth = _prepare_native_frame(input_file)
    native_input = result_dir / f"{algorithm_id}_native_input.csv"
    native.to_csv(native_input, index=False, encoding="utf-8-sig")

    labels, reported_accuracy, confusion_matrix, _ = _run_zhongshan(native, params)
    output_file = result_dir / f"{algorithm_id}_sorting_result.csv"
    clusters_found = _write_output(native, labels, output_file, DEFAULT_OUTPUT_CONFIDENCE)
    metrics = {
        "rows": int(len(native)),
        "clusters_found": clusters_found,
        "cluster_count": clusters_found,
        "reported_accuracy": reported_accuracy,
        "sorting_rate": reported_accuracy,
        "accuracy": reported_accuracy,
        "confidence": DEFAULT_OUTPUT_CONFIDENCE,
    }
    if confusion_matrix is not None:
        metrics["confusion_matrix_shape"] = list(np.asarray(confusion_matrix).shape)
    metrics.update(_evaluate(truth, labels))
    metrics_file = result_dir / f"{algorithm_id}_metrics.json"
    metrics_file.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "output_file": str(output_file),
        "native_input_file": str(native_input),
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
