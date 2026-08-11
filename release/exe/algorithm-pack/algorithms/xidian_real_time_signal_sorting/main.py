"""Platform adapter for the real-time Bayesian radar signal sorting algorithm."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
from typing import Any

os.environ.setdefault("LOKY_MAX_CPU_COUNT", str(os.cpu_count() or 1))
os.environ.setdefault("OMP_NUM_THREADS", str(os.cpu_count() or 1))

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

from bayesian_pulse_sorting import (
    SortingConfig,
    evaluate,
    run_pipeline_on_frame,
    select_auto_config,
    universal_sorting_config,
    with_updates,
)


REQUIRED_INPUT_COLUMNS = ["toa_s", "rf_MHz", "pw_us", "pa_dBm", "doa_deg"]
DATASET_INPUT_COLUMNS = ["TOA", "CF", "DOA", "PA", "PW"]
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


def _require_columns(df: pd.DataFrame, columns: list[str]) -> None:
    missing = [column for column in columns if column not in df.columns]
    if missing:
        raise ValueError(f"real_time_signal_sorting input missing columns: {', '.join(missing)}")


def _to_float_series(values: pd.Series) -> pd.Series:
    return pd.to_numeric(values, errors="coerce").replace([np.inf, -np.inf], np.nan)


def _bool_param(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return bool(value)


def _looks_like_dataset_input(df: pd.DataFrame) -> bool:
    return all(column in df.columns for column in DATASET_INPUT_COLUMNS)


def _dataset_to_platform_frame(dataset_df: pd.DataFrame) -> pd.DataFrame:
    cf = _to_float_series(dataset_df["CF"])
    pw = _to_float_series(dataset_df["PW"])
    toa = _to_float_series(dataset_df["TOA"])

    # 单位归一化统一走 shared/units.py
    rf_mhz = _UNITS.rf_to_mhz(cf, "CF")
    pw_us = _UNITS.pw_to_us(pw, "PW")
    toa_s = _UNITS.toa_to_seconds(toa, "TOA")

    return pd.DataFrame(
        {
            "pulse_index": np.arange(len(dataset_df), dtype=np.int64),
            "toa_s": toa_s,
            "rf_MHz": rf_mhz,
            "pw_us": pw_us,
            "pa_dBm": _to_float_series(dataset_df["PA"]),
            "doa_deg": _to_float_series(dataset_df["DOA"]),
        }
    )


def _prepare_algorithm_input(input_file: Path, output_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.Series | None]:
    source_df = pd.read_csv(input_file)
    if _looks_like_dataset_input(source_df):
        algorithm_df = pd.DataFrame(
            {
                "TOA": _to_float_series(source_df["TOA"]),
                "CF": _to_float_series(source_df["CF"]),
                "DOA": _to_float_series(source_df["DOA"]),
                "PA": _to_float_series(source_df["PA"]),
                "PW": _to_float_series(source_df["PW"]),
            }
        )
        valid_mask = algorithm_df[DATASET_INPUT_COLUMNS].notna().all(axis=1)
        algorithm_df = algorithm_df.loc[valid_mask].reset_index(drop=True)
        dataset_df = source_df.loc[valid_mask].reset_index(drop=True)
        platform_df = _dataset_to_platform_frame(dataset_df)
        # 透传真值列（供平台层计算统一准确率，算法本身不读取）
        if "RadarID" in dataset_df.columns:
            platform_df["RadarID"] = pd.to_numeric(dataset_df["RadarID"], errors="coerce")

        native_input_path = output_dir / "real_time_signal_sorting_native_input.csv"
        algorithm_df.to_csv(native_input_path, index=False, encoding="utf-8-sig")
        return algorithm_df, platform_df, None  # 算法不读真值

    platform_df = source_df
    if "pulse_index" not in platform_df.columns:
        platform_df = platform_df.copy()
        platform_df["pulse_index"] = np.arange(len(platform_df), dtype=np.int64)
    _require_columns(platform_df, REQUIRED_INPUT_COLUMNS)

    algorithm_df = pd.DataFrame(
        {
            "TOA": _to_float_series(platform_df["toa_s"]),
            "CF": _to_float_series(platform_df["rf_MHz"]) * 1_000_000.0,
            "DOA": _to_float_series(platform_df["doa_deg"]),
            "PA": _to_float_series(platform_df["pa_dBm"]),
            "PW": _to_float_series(platform_df["pw_us"]) / 1_000_000.0,
        }
    )
    valid_mask = algorithm_df[DATASET_INPUT_COLUMNS].notna().all(axis=1)
    algorithm_df = algorithm_df.loc[valid_mask].reset_index(drop=True)
    platform_df = platform_df.loc[valid_mask].reset_index(drop=True)

    prepared_path = output_dir / "real_time_signal_sorting_input.csv"
    algorithm_df.to_csv(prepared_path, index=False, encoding="utf-8-sig")
    return algorithm_df, platform_df, None


def _config_from_params(output_dir: Path, params: dict[str, Any]) -> SortingConfig:
    graph_edge_threshold = float(params.get("graph_edge_threshold", 0.88))
    global_merge_distance_factor = float(params.get("global_merge_distance_factor", 1.2))
    bayes_merge_weight = float(params.get("bayes_merge_weight", 0.15))
    group_min_compatibility = float(params.get("group_min_compatibility", 0.55))
    max_dispersion_growth = float(params.get("max_dispersion_growth", 1.45))
    max_conflict_fraction = float(params.get("max_conflict_fraction", 0.10))
    graph_neighbor_k = int(params.get("graph_neighbor_k", 6))
    config = SortingConfig(
        output_dir=output_dir,
        coarse_cluster_count=int(params.get("coarse_cluster_count", 16)),
        bgm_sample_size=int(params.get("bgm_sample_size", 18000)),
        bgm_max_components=int(params.get("bgm_max_components", 2)),
        bgm_max_iter=int(params.get("bgm_max_iter", 180)),
        graph_merge_rounds=int(params.get("graph_merge_rounds", 2)),
        graph_min_merge_fraction=float(params.get("graph_min_merge_fraction", 0.06)),
        graph_edge_threshold=graph_edge_threshold,
        graph_neighbor_k=graph_neighbor_k,
        global_merge_distance_factor=global_merge_distance_factor,
        bayes_merge_weight=bayes_merge_weight,
        group_min_compatibility=group_min_compatibility,
        max_dispersion_growth=max_dispersion_growth,
        max_conflict_fraction=max_conflict_fraction,
        auto_search_enabled=_bool_param(params.get("auto_search_enabled"), False),
        random_state=int(params.get("random_state", 42)),
    )
    config = universal_sorting_config(config)
    return with_updates(
        config,
        coarse_cluster_count=int(params.get("coarse_cluster_count", 16)),
        graph_edge_threshold=graph_edge_threshold,
        global_merge_distance_factor=global_merge_distance_factor,
        bayes_merge_weight=bayes_merge_weight,
        group_min_compatibility=group_min_compatibility,
        max_dispersion_growth=max_dispersion_growth,
        max_conflict_fraction=max_conflict_fraction,
        graph_neighbor_k=graph_neighbor_k,
        auto_search_enabled=_bool_param(params.get("auto_search_enabled"), config.auto_search_enabled),
    )


def _config_thresholds(config: SortingConfig) -> dict[str, Any]:
    return {
        "coarse_cluster_count": int(config.coarse_cluster_count),
        "graph_edge_threshold": float(config.graph_edge_threshold),
        "graph_neighbor_k": int(config.graph_neighbor_k),
        "global_merge_distance_factor": float(config.global_merge_distance_factor),
        "bayes_merge_weight": float(config.bayes_merge_weight),
        "group_min_compatibility": float(config.group_min_compatibility),
        "max_dispersion_growth": float(config.max_dispersion_growth),
        "max_conflict_fraction": float(config.max_conflict_fraction),
        "auto_search_enabled": bool(config.auto_search_enabled),
    }


def _platform_cluster_labels(
    cluster_ids: np.ndarray,
    noise_label: int | None = None,
) -> list[str]:
    """将内部整数簇编号转为平台 EC_xxx 格式。

    正常簇从 EC_001 开始（内部 0 → EC_001, 1 → EC_002, …）。
    只有明确标记为噪声的内部编号才映射为 EC_000。
    """
    values = np.asarray(cluster_ids, dtype=np.int64)
    labels: list[str] = []
    for value in values:
        if noise_label is not None and int(value) == noise_label:
            labels.append("EC_000")
        else:
            if int(value) < 0:
                raise ValueError(f"unexpected negative cluster id: {int(value)}")
            labels.append(f"EC_{int(value) + 1:03d}")
    return labels


def _write_native_output(
    algorithm_df: pd.DataFrame,
    cluster_ids: np.ndarray,
    output_path: Path,
) -> None:
    native_output = algorithm_df.copy()
    native_output["cluster_id"] = cluster_ids.astype(np.int32, copy=False)
    native_output.to_csv(output_path, index=False, encoding="utf-8-sig")


def _to_platform_output(
    platform_df: pd.DataFrame,
    cluster_ids: np.ndarray,
    output_path: Path,
    confidence: float,
) -> int:
    result = pd.DataFrame(
        {
            "pulse_index": pd.to_numeric(platform_df["pulse_index"], errors="coerce").fillna(0).astype("int64"),
            "toa_s": _to_float_series(platform_df["toa_s"]),
            "rf_MHz": _to_float_series(platform_df["rf_MHz"]),
            "pw_us": _to_float_series(platform_df["pw_us"]),
            "pa_dBm": _to_float_series(platform_df["pa_dBm"]),
            "doa_deg": _to_float_series(platform_df["doa_deg"]),
            "emitter_cluster_id": _platform_cluster_labels(cluster_ids),
            "confidence": max(0.0, min(float(confidence), 1.0)),
        }
    )
    columns = list(OUTPUT_COLUMNS)
    # 透传真值列到输出 CSV（供平台统一指标计算，识别算法本身不读取此列）
    if "RadarID" in platform_df.columns:
        truth_numeric = pd.to_numeric(platform_df["RadarID"], errors="coerce").fillna(0).astype(int)
        if int(truth_numeric.abs().sum()) > 0:
            result["RadarID"] = truth_numeric.values
            columns.append("RadarID")
    result.loc[:, columns].to_csv(output_path, index=False, encoding="utf-8-sig")
    return int(result["emitter_cluster_id"].nunique())


def run(config: dict) -> dict:
    input_file = Path(config["input_file"])
    output_dir = Path(config["output_dir"])
    params = dict(config.get("params") or {})
    output_dir.mkdir(parents=True, exist_ok=True)

    # 空 CSV 防护
    source = pd.read_csv(input_file, encoding="utf-8-sig", nrows=1)
    if source.empty:
        raise ValueError("输入 CSV 无数据行，请检查文件内容")

    algorithm_df, platform_df, _ = _prepare_algorithm_input(input_file, output_dir)
    sorting_config = _config_from_params(output_dir, params)
    active_config, auto_search_score, auto_search_rows = select_auto_config(algorithm_df, sorting_config)
    cluster_ids, diagnostics = run_pipeline_on_frame(algorithm_df, active_config)

    native_output = output_dir / "real_time_signal_sorting_clustered.csv"
    _write_native_output(algorithm_df, cluster_ids, native_output)

    platform_output = output_dir / "sorting_result.csv"
    cluster_count = _to_platform_output(
        platform_df, cluster_ids, platform_output,
        confidence=float(params.get("confidence", 0.85)),
    )

    # 受约束合并诊断（每轮一个 MergeDiagnostics）
    merge_diags_list: list[dict[str, Any]] = []
    if diagnostics.merge_diagnostics:
        from dataclasses import asdict as _asdict
        merge_diags_list = [_asdict(d) for d in diagnostics.merge_diagnostics]

    metrics = {
        "rows": int(len(platform_df)),
        "clusters_found": cluster_count,
        "coarse_cluster_count": int(diagnostics.coarse_cluster_count),
        "bayesian_cluster_count": int(diagnostics.bayesian_cluster_count),
        "merged_cluster_count": int(diagnostics.merged_cluster_count),
        "final_cluster_count": int(diagnostics.final_cluster_count),
        "merge_diagnostics": merge_diags_list,
        "strategy": "auto_search" if sorting_config.auto_search_enabled else "universal",
        "auto_search_score": float(auto_search_score) if np.isfinite(auto_search_score) else None,
        "auto_search_rows": int(auto_search_rows),
        "graph_edge_threshold": float(active_config.graph_edge_threshold),
        "graph_neighbor_k": int(active_config.graph_neighbor_k),
        "global_merge_distance_factor": float(active_config.global_merge_distance_factor),
        "bayes_merge_weight": float(active_config.bayes_merge_weight),
        "group_min_compatibility": float(active_config.group_min_compatibility),
        "max_dispersion_growth": float(active_config.max_dispersion_growth),
        "max_conflict_fraction": float(active_config.max_conflict_fraction),
        "auto_search_enabled": bool(sorting_config.auto_search_enabled),
        "requested_params": dict(params),
        "requested_thresholds": _config_thresholds(sorting_config),
        "active_thresholds": _config_thresholds(active_config),
        "thresholds_overridden_by_auto_search": bool(sorting_config.auto_search_enabled and _config_thresholds(sorting_config) != _config_thresholds(active_config)),
    }

    metrics_path = output_dir / "metrics.json"
    metrics_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")

    summary_path = output_dir / "real_time_signal_sorting_summary.json"
    summary_path.write_text(
        json.dumps(
            {
                "input_file": str(input_file),
                "native_output_file": str(native_output),
                "output_file": str(platform_output),
                **metrics,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    return {
        "output_file": str(platform_output),
        "clusters_found": cluster_count,
        "native_output_file": str(native_output),
        "summary_file": str(summary_path),
        "metrics_file": str(metrics_path),
    }


if __name__ == "__main__":
    raise SystemExit("This adapter is intended to be called by the platform plugin runner.")
