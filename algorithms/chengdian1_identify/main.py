"""Platform adapter for the chengdian1 recognition algorithm."""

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
    "emitter_cluster_id",
    "pulse_count",
    "radar_type",
    "work_mode",
    "frequency_range_MHz",
    "pw_range_us",
    "pri_feature",
    "doa_range_deg",
    "confidence",
    "matched_target_id",
]


# 成电1随算法带来的 radar_database.mat 里存在少量型号名录入错误。
# 这里仅在平台适配层把明显错别字归一到平台统一型号库名称，
# 不改变算法入口、前端参数、输出字段或平台调用方式。
MODEL_NAME_ALIASES = {
    "DAKD-舰载6": "DZKD-舰载6",
    "DCKD-舰载3": "DZKD-舰载3",
}


def _normalize_model_name(value: Any) -> str:
    model = str(value).strip()
    return MODEL_NAME_ALIASES.get(model, model)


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


def _cluster_numbers(values: pd.Series) -> pd.Series:
    extracted = values.astype(str).str.extract(r"(\d+)", expand=False)
    return pd.to_numeric(extracted, errors="coerce").fillna(0).astype(int)


def _prepare_algorithm_input(
    input_file: Path, output_dir: Path
) -> tuple[Path, pd.DataFrame, np.ndarray | None]:
    source = pd.read_csv(input_file, encoding="utf-8-sig")
    toa_col = _first_column(source, ["toa_s", "TOA", "toa", "toa_us"])
    cf_col = _first_column(source, ["CF", "RF", "rf_MHz", "rf"])
    doa_col = _first_column(source, ["DOA", "doa_deg", "doa"])
    pw_col = _first_column(source, ["PW", "pw_us", "pw"])
    pa_col = _first_column(source, ["PA", "pa_dBm", "pa"])
    truth_col = _first_column(source, ["RadarID", "radar_id", "true_label", "emitter_id"])
    cluster_col = _first_column(source, ["emitter_cluster_id", "SortLabel", "sort_label", "cluster_id", "ID"])
    missing = [
        name
        for name, column in {"TOA": toa_col, "CF/RF": cf_col, "DOA": doa_col, "PW": pw_col}.items()
        if column is None
    ]
    if missing:
        raise ValueError(f"chengdian1 recognition input missing columns: {', '.join(missing)}")
    toa = _to_float(source[toa_col])
    cf = _to_float(source[cf_col])
    pw = _to_float(source[pw_col])
    prepared_data: dict[str, Any] = {
        "RadarID": _to_float(source[truth_col]).fillna(0).astype(int) if truth_col else 0,
        "TOA": _UNITS.toa_to_seconds(toa, str(toa_col)),
        "DOA": _to_float(source[doa_col]),
        "CF": _UNITS.rf_to_mhz(cf, str(cf_col)),
        "PW": _UNITS.pw_to_us(pw, str(pw_col)),
        "PA": _to_float(source[pa_col]) if pa_col else 0.0,
    }
    if cluster_col:
        prepared_data["_SourceCluster"] = _cluster_numbers(source[cluster_col])
    prepared = pd.DataFrame(prepared_data)
    prepared = prepared.dropna(subset=["TOA", "DOA", "CF", "PW", "PA"]).reset_index(drop=True)
    source_labels = prepared.pop("_SourceCluster").to_numpy(dtype=np.int32) if "_SourceCluster" in prepared else None
    prepared_path = output_dir / "chengdian1_recognition_v1_input.csv"
    prepared.to_csv(prepared_path, index=False, encoding="utf-8-sig")
    return prepared_path, prepared, source_labels


def _range_text(values: pd.Series, precision: int = 3) -> str:
    numeric = _to_float(values).dropna()
    if numeric.empty:
        return "-"
    return f"{numeric.min():.{precision}f},{numeric.max():.{precision}f}"


def _pri_feature(toa_seconds: pd.Series) -> str:
    toa_us = _to_float(toa_seconds).dropna().sort_values() * 1_000_000.0
    if len(toa_us) < 3:
        return "unknown"
    dtoa = toa_us.diff().dropna()
    dtoa = dtoa[dtoa > 0]
    if dtoa.empty:
        return "unknown"
    median = float(dtoa.median())
    cv = float(dtoa.std(ddof=0) / max(abs(median), 1e-12))
    kind = "fixed" if cv < 0.03 else "jitter" if cv < 0.2 else "agile"
    return f"{kind}; median PRI {median:.3f} us"


def _connect_args(params: dict[str, Any], plugin_dir: Path, result_dir: Path) -> list[Any]:
    database_file = Path(params.get("database_file") or "radar_database.mat")
    if not database_file.is_absolute():
        database_file = plugin_dir / database_file
    return [
        params.get("pri_min", 0.5),
        params.get("pri_max", 2000),
        params.get("theta", 0.2),
        params.get("block_combine_num", 2),
        params.get("con_num", 3),
        params.get("pulse_num_thr", 40),
        params.get("space", 60),
        params.get("jit_num", 4),
        "PlotResults",
        "false",
        "PlotVisible",
        "false",
        "ShowConnectOutput",
        "false",
        "RecognizeRadar",
        "true",
        "DatabaseFile",
        str(database_file),
        "InteractiveDatabase",
        "false",
        "AutoAddDatabase",
        "false",
        "RecognitionTolerance",
        params.get("recognition_tolerance", 0.15),
        "PlotFolder",
        str(result_dir / "plots"),
    ]


def _write_recognition_output(
    native: pd.DataFrame,
    labels: np.ndarray,
    label_file: Path,
    output_file: Path,
    known_models: dict[int, str] | None = None,
) -> tuple[int, float]:
    models: dict[int, str] = dict(known_models or {})
    if not models and label_file.exists():
        labeled = pd.read_csv(label_file, encoding="utf-8-sig")
        sort_col = _first_column(labeled, ["SortLabel", "sort_label", "dzkdgl ID", "ID"])
        model_col = _first_column(labeled, ["RadarModel", "radar_model", "model"])
        if sort_col and model_col:
            for label, group in labeled.groupby(sort_col, sort=True):
                try:
                    label_int = int(float(label))
                except Exception:
                    continue
                names = [
                    _normalize_model_name(item)
                    for item in group[model_col].dropna().tolist()
                    if str(item).strip()
                ]
                models[label_int] = names[0] if names else f"Radar_{label_int}"
    rows: list[dict[str, Any]] = []
    for label in sorted({int(value) for value in labels if int(value) > 0}):
        mask = labels == label
        group = native.loc[mask]
        model = _normalize_model_name(models.get(label, f"Radar_{label}"))
        known = model.lower() not in {"unknown", "unclassified", ""}
        rows.append(
            {
                "emitter_cluster_id": f"EC_{label:03d}",
                "pulse_count": int(len(group)),
                "radar_type": model,
                "work_mode": "chengdian1_expert_match",
                "frequency_range_MHz": _range_text(group["CF"], 3),
                "pw_range_us": _range_text(group["PW"], 3),
                "pri_feature": _pri_feature(group["TOA"]),
                "doa_range_deg": _range_text(group["DOA"], 2),
                "confidence": 0.85 if known else 0.5,
                # 任务目标库关联由平台完成；雷达型号名称不能冒充目标ID。
                "matched_target_id": "",
            }
        )
    result_df = pd.DataFrame(rows, columns=OUTPUT_COLUMNS)
    result_df.to_csv(output_file, index=False, encoding="utf-8-sig")
    mean_confidence = float(result_df["confidence"].mean()) if not result_df.empty else 0.0
    return int(len(result_df)), mean_confidence


def _read_accuracy_metrics(accuracy_file: Path) -> dict[str, Any]:
    if not accuracy_file.exists():
        return {}
    try:
        accuracy_df = pd.read_csv(accuracy_file, encoding="utf-8-sig")
    except Exception:
        return {}
    required = {"LabelPulses", "CorrectPulses", "WrongPulses", "LabelAccuracyPercent"}
    if not required.issubset(set(accuracy_df.columns)):
        return {}
    label_pulses = _to_float(accuracy_df["LabelPulses"]).fillna(0)
    correct_pulses = _to_float(accuracy_df["CorrectPulses"]).fillna(0)
    wrong_pulses = _to_float(accuracy_df["WrongPulses"]).fillna(0)
    label_accuracy = _to_float(accuracy_df["LabelAccuracyPercent"]).dropna()
    total = int(label_pulses.sum())
    correct = int(correct_pulses.sum())
    wrong = int(wrong_pulses.sum())
    classified_accuracy = float(correct / total) if total else 0.0
    average_sorting_accuracy = float(label_accuracy.mean() / 100.0) if not label_accuracy.empty else 0.0
    return {
        "sorting_accuracy": classified_accuracy,
        "sorted_classified_accuracy": classified_accuracy,
        "sorted_overall_accuracy": classified_accuracy,
        "average_sorting_accuracy": average_sorting_accuracy,
        "sorting_correct_pulses": correct,
        "sorting_wrong_pulses": wrong,
        "sorting_total_pulses": total,
    }


def _recognize_existing_clusters(
    native: pd.DataFrame,
    labels: np.ndarray,
    connect_args: list[Any],
    database_file: Path,
    result_dir: Path,
) -> dict[int, str]:
    from ceshi_with_recognition1 import make_options, parse_inputs, recognize_and_update_database

    toa_seconds = _to_float(native["TOA"]).to_numpy(dtype=float)
    toa_us = toa_seconds * 1_000_000.0
    cf = _to_float(native["CF"]).to_numpy(dtype=float)
    doa = _to_float(native["DOA"]).to_numpy(dtype=float)
    pw = _to_float(native["PW"]).to_numpy(dtype=float)
    pa = _to_float(native["PA"]).to_numpy(dtype=float)
    opt = make_options(cf, doa, pw, 1_000_000.0)
    _, opt = parse_inputs(
        np.array([0.5, 2000, 0.2, 2, 3, 40, 60, 4], dtype=float),
        opt,
        *connect_args,
    )
    radar_models, _, _ = recognize_and_update_database(
        labels,
        toa_us,
        toa_seconds,
        np.arange(len(native), dtype=np.int64),
        cf,
        doa,
        pw,
        pa,
        database_file,
        result_dir / "chengdian1_existing_clusters_recognition.csv",
        opt,
    )
    return {index: str(model) for index, model in enumerate(radar_models, start=1) if str(model).strip()}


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
    from ceshi_with_recognition1 import ceshi_with_recognition

    input_file = Path(config["input_file"])
    output_dir = Path(config["output_dir"])
    params = dict(config.get("params") or {})
    algorithm_id = str((config.get("algorithm") or {}).get("algorithm_id") or "chengdian1_recognition_v1")
    result_dir = output_dir
    result_dir.mkdir(parents=True, exist_ok=True)

    prepared_path, native, source_labels = _prepare_algorithm_input(input_file, result_dir)
    connect_args = _connect_args(params, plugin_dir, result_dir)
    known_models: dict[int, str] | None = None
    if source_labels is not None and np.any(source_labels > 0):
        labels = source_labels
        database_file = Path(params.get("database_file") or "radar_database.mat")
        if not database_file.is_absolute():
            database_file = plugin_dir / database_file
        known_models = _recognize_existing_clusters(native, labels, connect_args, database_file, result_dir)
        group_count = int(np.unique(labels[labels > 0]).size)
        feature_count = group_count
        fragment_count = 0
    else:
        labels, groups, features, pieces = ceshi_with_recognition(prepared_path, *connect_args)
        labels = np.asarray(labels, dtype=np.int32)
        group_count = int(len(groups))
        feature_count = int(len(features))
        fragment_count = int(len(pieces))
    label_file = _existing_variant_path(prepared_path, ["_balanced_with_labels.csv", "_untitled_with_labels.csv"])
    output_file = result_dir / f"{algorithm_id}_recognition_result.csv"
    emitter_count, mean_confidence = _write_recognition_output(
        native, labels, label_file, output_file, known_models=known_models
    )
    accuracy_file = _existing_variant_path(prepared_path, ["_balanced_accuracy.csv", "_untitled_accuracy.csv"])
    metrics = {
        "rows": int(len(native)),
        "emitters_recognized": emitter_count,
        "mean_confidence": mean_confidence,
        "group_count": group_count,
        "feature_count": feature_count,
        "fragment_count": fragment_count,
        "reused_sorting_clusters": source_labels is not None and bool(np.any(source_labels > 0)),
    }
    metrics.update(_read_accuracy_metrics(accuracy_file))
    metrics_file = result_dir / f"{algorithm_id}_metrics.json"
    metrics_file.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "output_file": str(output_file),
        "emitters_recognized": emitter_count,
        "native_output_file": str(label_file if label_file.exists() else prepared_path),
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
