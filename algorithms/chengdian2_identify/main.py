"""Platform adapter for the chengdian2 neural radar identification algorithm."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import types
import time
from pathlib import Path
from typing import Any

import numpy as np


def _load_shared_units():
    shared_path = Path(__file__).resolve().parents[1] / "shared" / "units.py"
    spec = importlib.util.spec_from_file_location("_shared_units", shared_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["_shared_units"] = module
    spec.loader.exec_module(module)
    return module


_UNITS = _load_shared_units()
import pandas as pd


def _load_label_helpers():
    shared_path = Path(__file__).resolve().parents[1] / "shared" / "radar_library_labels.py"
    spec = importlib.util.spec_from_file_location("_radar_library_labels_chengdian2", shared_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["_radar_library_labels_chengdian2"] = module
    spec.loader.exec_module(module)
    return module


_LABELS = _load_label_helpers()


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
    "presence",
    "true_presence",
    "predicted_presence",
    "decision",
    "group_count",
    "pulse_count",
    "pulse_ratio",
]


def _to_float(values: pd.Series) -> pd.Series:
    return pd.to_numeric(values, errors="coerce").replace([np.inf, -np.inf], np.nan)


def _first_column(source: pd.DataFrame, candidates: list[str]) -> str | None:
    normalized = {str(column).strip().lower(): column for column in source.columns}
    for candidate in candidates:
        column = normalized.get(candidate.lower())
        if column is not None:
            return column
    return None


def _usable_unique_count(source: pd.DataFrame, column: str | None) -> int:
    if column is None or column not in source.columns:
        return 0
    values = source[column].dropna()
    if values.empty:
        return 0
    normalized = values.astype(str).str.strip()
    normalized = normalized[normalized != ""]
    return int(normalized.nunique())


def _choose_group_column(source: pd.DataFrame) -> str | None:
    """Choose the column used to split pulses before model inference.

    The original chengdian2 TestModel.py groups by the last column of
    PDW_receiver_labeled.csv, i.e. ``dzkdgl ID``.  The platform-normalized CSV
    may instead contain ``emitter_cluster_id``.  In a few UI-generated files the
    converter accidentally filled ``emitter_cluster_id`` with a single EC_000
    while the uploaded sample still carried ``RadarID`` / ``true_label``.
    Running the model on that single synthetic group collapses all 19 sources
    into one prediction, so we prefer a non-degenerate cluster column and only
    fall back to truth labels when no useful cluster label is present.
    """

    cluster_candidates = [
        "emitter_cluster_id",
        "dzkdgl ID",
        "dzkdgl_id",
        "dzkdglID",
        "cluster_id",
        "SortLabel",
        "sort_label",
        "label",
        "ID",
    ]
    truth_candidates = ["RadarID", "radar_id", "true_label", "trueLabel", "emitter_id"]

    selected = _first_column(source, cluster_candidates)
    if _usable_unique_count(source, selected) > 1:
        return selected

    for candidate in cluster_candidates:
        column = _first_column(source, [candidate])
        if _usable_unique_count(source, column) > 1:
            return column

    for candidate in truth_candidates:
        column = _first_column(source, [candidate])
        if _usable_unique_count(source, column) > 1:
            return column

    return selected or _first_column(source, truth_candidates)


def _range_text(values: pd.Series, precision: int = 2) -> str:
    numeric = _to_float(values).dropna()
    if numeric.empty:
        return ""
    return f"{numeric.min():.{precision}f},{numeric.max():.{precision}f}"


def _prepare_model_frame(df: pd.DataFrame) -> pd.DataFrame:
    toa_col = _first_column(df, ["toa_s", "toa_us", "TOA(s)", "TOA", "toa"])
    rf_col = _first_column(df, ["rf_MHz", "CF(Hz)", "CF", "RF", "rf"])
    pw_col = _first_column(df, ["pw_us", "PW(s)", "PW", "pw"])
    doa_col = _first_column(df, ["doa_deg", "DOA(deg)", "DOA", "doa"])
    pa_col = _first_column(df, ["pa_dBm", "PA", "pa"])
    cluster_col = _choose_group_column(df)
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
        raise ValueError(f"chengdian2 recognition input missing columns: {', '.join(missing)}")

    toa = _to_float(df[toa_col])
    toa_seconds = _UNITS.toa_to_seconds(toa, str(toa_col))

    rf = _to_float(df[rf_col])
    cf_mhz = _UNITS.rf_to_mhz(rf, str(rf_col))
    pw = _to_float(df[pw_col])
    pw_us = _UNITS.pw_to_us(pw, str(pw_col))

    model_frame = pd.DataFrame(
        {
            "TOA": toa_seconds,
            "DOA": _to_float(df[doa_col]),
            "CF": cf_mhz,
            "PW": pw_us,
            "PA": _to_float(df[pa_col]) if pa_col else 0.0,
            "emitter_cluster_id": df[cluster_col].astype(str),
        }
    ).dropna(subset=["TOA", "DOA", "CF", "PW"]).copy()
    model_frame.attrs["group_column"] = str(cluster_col)
    model_frame.attrs["group_count"] = int(model_frame["emitter_cluster_id"].nunique())
    return model_frame


def _load_metadata(plugin_dir: Path, metadata_path: Path | None) -> tuple[np.ndarray | None, np.ndarray | None, np.ndarray | None]:
    if metadata_path is None or not metadata_path.exists():
        return None, None, None
    metadata = np.load(metadata_path)
    mean = metadata["mean"] if "mean" in metadata else None
    std = metadata["std"] if "std" in metadata else None
    label_ids = metadata["label_ids"].astype(int) if "label_ids" in metadata else None
    return mean, std, label_ids


def _install_clustering_read_file_fallback() -> None:
    if "ClusteringandSorting" in sys.modules:
        return

    module = types.ModuleType("ClusteringandSorting")

    def read_file(path):
        return pd.read_csv(path, encoding="utf-8-sig")

    module.read_file = read_file
    sys.modules["ClusteringandSorting"] = module


def _recognize_with_model(plugin_dir: Path, model_df: pd.DataFrame, params: dict[str, Any]) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    runtime_mode = str(params.get("runtime_mode") or params.get("mode") or "pretrained_inference").lower()
    if runtime_mode in {"train", "training", "retrain", "fine_tune", "finetune"}:
        raise ValueError("chengdian2_recognition_v1 is an inference-only interface; use the training script separately")

    if str(plugin_dir) not in sys.path:
        sys.path.insert(0, str(plugin_dir))
    _install_clustering_read_file_fallback()
    try:
        import torch
        from TestModel import SortNet, infer_dataframe_by_last_column, label_name_map
    except Exception as exc:
        raise RuntimeError("chengdian2 recognition requires torch in the backend Python environment") from exc

    model_path = Path(params.get("model_path") or "best_model4.pth")
    if not model_path.is_absolute():
        model_path = plugin_dir / model_path
    if not model_path.exists():
        raise FileNotFoundError(f"model file not found: {model_path}")

    metadata_path = Path(params.get("metadata_path") or "best_model4_meta.npz")
    if not metadata_path.is_absolute():
        metadata_path = plugin_dir / metadata_path
    if not metadata_path.exists():
        raise FileNotFoundError(f"metadata file not found: {metadata_path}")
    mean, std, label_ids = _load_metadata(plugin_dir, metadata_path)
    warnings: list[str] = []
    if mean is None or std is None or label_ids is None:
        raise ValueError("metadata must contain mean, std, and label_ids")

    # 和当前 TestModel.py 保持一致：固定使用 CPU，避免界面与命令行结果不一致
    device = torch.device("cpu")
    state_dict = torch.load(model_path, map_location=device)
    model_window_size = int(state_dict["attention1.weight"].shape[0]) if "attention1.weight" in state_dict else int(params.get("window_size", 128))
    requested_window_size = int(params.get("window_size", model_window_size))
    if requested_window_size != model_window_size:
        raise ValueError(f"window_size={requested_window_size} does not match model input length {model_window_size}")
    if "classfier.weight" not in state_dict:
        raise ValueError("model state_dict is missing classfier.weight")
    class_num = int(state_dict["classfier.weight"].shape[0])
    labels_csv = params.get("_radar_library_labels_csv")
    if not labels_csv:
        raise ValueError("platform did not provide _radar_library_labels_csv")
    label_ids = np.asarray(
        _LABELS.validate_label_ids(label_ids, class_num, labels_csv),
        dtype=int,
    )
    model = SortNet(d_in=model_window_size, in_channels=3, dilation=2, class_num=class_num)
    model.load_state_dict(state_dict)
    model = model.to(device).float()
    model.eval()

    effective_step = int(params.get("step", 64))
    effective_batch_size = int(params.get("batch_size", 256))
    group_results, row_results = infer_dataframe_by_last_column(
        df=model_df,
        model=model,
        device=device,
        group_col=model_df.columns[-1],
        feature_cols=("DOA", "CF", "PW"),
        sort_col="TOA",
        window_size=model_window_size,
        step=effective_step,
        pad_short=True,
        pad_mode="repeat_last",
        mean=mean,
        std=std,
        label_ids=label_ids,
        batch_size=effective_batch_size,
    )
    # 当前 TestModel.py 的终端输出是按真实型号集合与检出型号集合做统计。
    # 这里返回 group / row 结果，同时让后续汇总输出和刚刚的命令行结果一致。
    return group_results, row_results, warnings


def _all_radar_names(plugin_dir: Path) -> list[str]:
    try:
        if str(plugin_dir) not in sys.path:
            sys.path.insert(0, str(plugin_dir))
        from TestModel import label_name_map

        return [label_name_map[index] for index in sorted(label_name_map)]
    except Exception:
        return []


def _truth_types_from_source(source: pd.DataFrame, plugin_dir: Path) -> set[str]:
    truth_col = _first_column(source, ["RadarID", "radar_id", "true_label", "trueLabel", "emitter_id"])
    if truth_col is None:
        return set()
    try:
        if str(plugin_dir) not in sys.path:
            sys.path.insert(0, str(plugin_dir))
        from TestModel import label_name_map
    except Exception:
        label_name_map = {}

    truth_types: set[str] = set()
    for value in _to_float(source[truth_col]).dropna().astype(int).unique():
        name = label_name_map.get(int(value) - 1)
        if name:
            truth_types.add(str(name))
    return truth_types


def _presence_decision(true_has: bool | None, pred_has: bool) -> str:
    if true_has is None:
        return "检出" if pred_has else "未检出"
    if true_has and pred_has:
        return "正确检出"
    if true_has and not pred_has:
        return "漏检"
    if not true_has and pred_has:
        return "虚警"
    return "正确排除"


def _apply_presence_check(result_df: pd.DataFrame, truth_types: set[str]) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    checked = result_df.copy()
    has_truth = bool(truth_types)
    true_presence_values: list[str] = []
    predicted_presence_values: list[str] = []
    decision_values: list[str] = []
    for _, row in checked.iterrows():
        name = str(row.get("radar_type") or row.get("matched_target_id") or row.get("emitter_cluster_id") or "")
        pred_has = str(row.get("presence") or "") == "有" or int(float(row.get("pulse_count") or 0)) > 0
        true_has = (name in truth_types) if has_truth else None
        true_presence_values.append("有" if true_has else "无" if has_truth else "")
        predicted_presence_values.append("有" if pred_has else "无")
        decision_values.append(_presence_decision(true_has, pred_has))

    checked["true_presence"] = true_presence_values
    checked["predicted_presence"] = predicted_presence_values
    checked["decision"] = decision_values

    presence_df = pd.DataFrame(
        [
            {
                "序号": index + 1,
                "辐射源型号": row["radar_type"],
                "真实有无": row["true_presence"] if has_truth else "",
                "预测有无": row["predicted_presence"],
                "判定结果": row["decision"],
            }
            for index, row in checked.iterrows()
        ]
    )
    detected_types = set(checked.loc[checked["predicted_presence"] == "有", "radar_type"].astype(str))
    if has_truth:
        hit = truth_types & detected_types
        miss = truth_types - detected_types
        false_alarm = detected_types - truth_types
    else:
        hit, miss, false_alarm = set(), set(), set()
    return checked, presence_df, {
        "true_source_count": len(truth_types) if has_truth else None,
        "detected_source_count": len(detected_types),
        "hit_count": len(hit) if has_truth else None,
        "miss_count": len(miss) if has_truth else None,
        "false_alarm_count": len(false_alarm) if has_truth else None,
        "miss_types": sorted(miss) if has_truth else [],
        "false_alarm_types": sorted(false_alarm) if has_truth else [],
    }


def _build_presence_output(
    row_results: pd.DataFrame,
    group_results: pd.DataFrame,
    all_names: list[str],
) -> tuple[pd.DataFrame, int]:
    total_rows = max(int(len(row_results)), 1)
    detected_rows: dict[str, dict[str, Any]] = {}
    valid_rows = row_results.dropna(subset=["type"]).copy() if "type" in row_results else pd.DataFrame()
    valid_groups = group_results.dropna(subset=["type"]).copy() if "type" in group_results else pd.DataFrame()

    for radar_type, group in valid_rows.groupby("type", sort=False):
        source_name = str(radar_type)
        source_groups = valid_groups[valid_groups["type"].astype(str) == source_name]
        radar_ids = pd.to_numeric(source_groups.get("radar_id"), errors="coerce").dropna().astype(int).unique()
        class_indexes = pd.to_numeric(source_groups.get("pred_idx"), errors="coerce").dropna().astype(int).unique()
        if len(radar_ids) != 1 or len(class_indexes) != 1:
            raise ValueError(f"inconsistent class evidence for radar type {source_name}")
        group_confidence = (
            float(pd.to_numeric(source_groups.get("confidence"), errors="coerce").dropna().mean())
            if "confidence" in source_groups and not source_groups.empty
            else float(pd.to_numeric(group.get("confidence"), errors="coerce").dropna().mean())
            if "confidence" in group
            else 0.0
        )
        detected_rows[source_name] = {
            "emitter_cluster_id": source_name,
            "predicted_radar_id": int(radar_ids[0]),
            "raw_class_index": int(class_indexes[0]),
            "raw_algorithm_label": source_name,
            "is_unknown": False,
            "radar_type": source_name,
            "work_mode": "detected_source",
            "frequency_range_MHz": _range_text(group["CF"], 2) if "CF" in group else "",
            "pw_range_us": _range_text(group["PW"], 3) if "PW" in group else "",
            "pri_feature": f"簇数:{int(source_groups['group_id'].nunique()) if 'group_id' in source_groups else 0}; 脉冲数:{int(len(group))}",
            "doa_range_deg": _range_text(group["DOA"], 2) if "DOA" in group else "",
            "confidence": group_confidence,
            "matched_target_id": "",
            "presence": "有",
            "true_presence": "",
            "predicted_presence": "有",
            "decision": "检出",
            "group_count": int(source_groups["group_id"].nunique()) if "group_id" in source_groups else 0,
            "pulse_count": int(len(group)),
            "pulse_ratio": float(len(group) / total_rows),
        }

    ordered_names = all_names or sorted(detected_rows)
    for source_name in sorted(set(detected_rows) - set(ordered_names)):
        ordered_names.append(source_name)

    rows = []
    for source_name in ordered_names:
        if source_name in detected_rows:
            rows.append(detected_rows[source_name])
        else:
            rows.append(
                {
                    "emitter_cluster_id": source_name,
                    "predicted_radar_id": "",
                    "raw_class_index": "",
                    "raw_algorithm_label": source_name,
                    "is_unknown": True,
                    "radar_type": source_name,
                    "work_mode": "absent_source",
                    "frequency_range_MHz": "",
                    "pw_range_us": "",
                    "pri_feature": "簇数:0; 脉冲数:0",
                    "doa_range_deg": "",
                    "confidence": 0.0,
                    "matched_target_id": "",
                    "presence": "无",
                    "true_presence": "",
                    "predicted_presence": "无",
                    "decision": "未检出",
                    "group_count": 0,
                    "pulse_count": 0,
                    "pulse_ratio": 0.0,
                }
            )
    result_df = pd.DataFrame(rows, columns=OUTPUT_COLUMNS)
    detected_count = int((result_df["presence"] == "有").sum()) if not result_df.empty else 0
    return result_df, detected_count


def _build_cluster_output(
    row_results: pd.DataFrame,
    group_results: pd.DataFrame,
) -> pd.DataFrame:
    """Build the primary recognition result without losing sorting cluster IDs."""

    total_rows = max(int(len(row_results)), 1)
    row_summaries: dict[str, dict[str, Any]] = {}
    if "emitter_cluster_id" in row_results:
        for group_id, rows in row_results.groupby("emitter_cluster_id", sort=False):
            row_summaries[str(group_id)] = {
                "frequency_range_MHz": _range_text(rows["CF"], 2) if "CF" in rows else "",
                "pw_range_us": _range_text(rows["PW"], 3) if "PW" in rows else "",
                "doa_range_deg": _range_text(rows["DOA"], 2) if "DOA" in rows else "",
                "pulse_count": int(len(rows)),
            }

    rows: list[dict[str, Any]] = []
    valid_groups = group_results.dropna(subset=["type"]).copy() if "type" in group_results else pd.DataFrame()
    for _, group in valid_groups.iterrows():
        group_id = str(group.get("group_id") or "").strip()
        if not group_id:
            continue
        radar_type = str(group.get("type") or "").strip()
        radar_id = pd.to_numeric(pd.Series([group.get("radar_id")]), errors="coerce").iloc[0]
        class_index = pd.to_numeric(pd.Series([group.get("pred_idx")]), errors="coerce").iloc[0]
        confidence = pd.to_numeric(pd.Series([group.get("confidence")]), errors="coerce").iloc[0]
        summary = row_summaries.get(group_id, {})
        pulse_count = int(group.get("n_rows") or summary.get("pulse_count") or 0)
        rows.append(
            {
                "emitter_cluster_id": group_id,
                "predicted_radar_id": int(radar_id) if pd.notna(radar_id) else "",
                "raw_class_index": int(class_index) if pd.notna(class_index) else "",
                "raw_algorithm_label": radar_type,
                "is_unknown": False,
                "radar_type": radar_type,
                "work_mode": "cluster_prediction",
                "frequency_range_MHz": summary.get("frequency_range_MHz", ""),
                "pw_range_us": summary.get("pw_range_us", ""),
                "pri_feature": f"脉冲数:{pulse_count}",
                "doa_range_deg": summary.get("doa_range_deg", ""),
                "confidence": float(confidence) if pd.notna(confidence) else 0.0,
                "matched_target_id": "",
                "presence": "有",
                "true_presence": "",
                "predicted_presence": "有",
                "decision": "检出",
                "group_count": 1,
                "pulse_count": pulse_count,
                "pulse_ratio": float(pulse_count / total_rows),
            }
        )
    return pd.DataFrame(rows, columns=OUTPUT_COLUMNS)


def run(config: dict) -> dict:
    started_at = time.perf_counter()
    input_file = Path(config["input_file"])
    output_dir = Path(config["output_dir"])
    params = dict(config.get("params") or {})
    plugin_dir = Path(__file__).resolve().parent
    output_dir.mkdir(parents=True, exist_ok=True)

    source = pd.read_csv(input_file, encoding="utf-8-sig")
    model_df = _prepare_model_frame(source)
    input_row_count = int(len(model_df))
    group_results, row_results, warnings = _recognize_with_model(plugin_dir, model_df, params)

    catalog_df, detected_count = _build_presence_output(row_results, group_results, _all_radar_names(plugin_dir))
    catalog_df, presence_df, presence_metrics = _apply_presence_check(catalog_df, _truth_types_from_source(source, plugin_dir))
    result_df = _build_cluster_output(row_results, group_results)
    output_file = output_dir / "recognition_result.csv"
    result_df.to_csv(output_file, index=False, encoding="utf-8-sig")
    presence_output = output_dir / "presence_result.csv"
    presence_df.to_csv(presence_output, index=False, encoding="utf-8-sig")
    row_output = output_dir / "chengdian2_row_recognition.csv"
    row_results.to_csv(row_output, index=False, encoding="utf-8-sig")
    group_output = output_dir / "chengdian2_group_recognition.csv"
    group_results.to_csv(group_output, index=False, encoding="utf-8-sig")
    expected_emitters = int(params.get("preflight_expected_emitters") or params.get("expected_emitters") or 19)
    preflight_passed = detected_count == expected_emitters
    if params.get("preflight_check", True) and not preflight_passed:
        warnings.append(f"preflight expected {expected_emitters} detected emitters, got {detected_count}")
    metrics = {
        "emitters_recognized": detected_count,
        "preflight_expected_emitters": expected_emitters,
        "preflight_detected_emitters": detected_count,
        "preflight_passed": preflight_passed,
        **{f"preflight_{key}": value for key, value in presence_metrics.items() if value is not None},
        "source_catalog_count": int(len(catalog_df)),
        "mean_confidence": float(result_df.loc[result_df["presence"] == "有", "confidence"].mean()) if detected_count else 0.0,
        "model_path": str(params.get("model_path") or "best_model4.pth"),
        "metadata_path": str(params.get("metadata_path") or "best_model4_meta.npz"),
        "runtime_mode": "pretrained_inference",
        "inference_only": True,
        "training_invoked": False,
        "input_rows": input_row_count,
        "cluster_count": int(len(group_results)),
        "input_group_column": str(model_df.attrs.get("group_column") or "emitter_cluster_id"),
        "input_group_count": int(model_df.attrs.get("group_count") or 0),
        "window_size": int(params.get("window_size", 128)),
        "step": int(params.get("step", 64)),
        "batch_size": int(params.get("batch_size", 256)),
        "elapsed_seconds": round(time.perf_counter() - started_at, 3),
        "warnings": warnings,
    }
    (output_dir / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "output_file": str(output_file),
        "presence_output_file": str(presence_output),
        "row_output_file": str(row_output),
        "group_output_file": str(group_output),
        "emitters_recognized": detected_count,
        "metrics_file": str(output_dir / "metrics.json"),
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
