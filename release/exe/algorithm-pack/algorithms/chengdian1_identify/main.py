"""Platform adapter for the chengdian1 recognition algorithm."""

from __future__ import annotations

import importlib.util
import json
import math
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

# 成电1算法自带 radar_database.mat 中，缩放后数据库第 20 条的参数
# (RF≈9.82, PRI≈7.5, DOA≈32.1) 与平台标准目标库/数据真值中的
# DZKD-舰载2 对应，但原 MAT 文件里 model_name 写成了 DZKD-舰载3。
# 只按数据库条目序号修正，避免把真正的 DZKD-舰载3（例如第 26 条）误改。
DATABASE_INDEX_MODEL_ALIASES = {
    20: "DZKD-舰载2",
}


def _normalize_model_name(value: Any) -> str:
    model = str(value).strip()
    return MODEL_NAME_ALIASES.get(model, model)


def _normalize_database_model_name(database_index: int, value: Any) -> str:
    model = DATABASE_INDEX_MODEL_ALIASES.get(int(database_index), str(value).strip())
    return _normalize_model_name(model)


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
    if not cluster_col:
        raise ValueError("chengdian1 recognition input must be a sorting result with emitter_cluster_id/SortLabel")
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
    prepared_data["_SourceCluster"] = _cluster_numbers(source[cluster_col])
    prepared = pd.DataFrame(prepared_data)
    prepared = prepared.dropna(subset=["TOA", "DOA", "CF", "PW", "PA"]).reset_index(drop=True)
    source_labels = prepared.pop("_SourceCluster").to_numpy(dtype=np.int32) if "_SourceCluster" in prepared else None
    if source_labels is None or not np.any(source_labels > 0):
        raise ValueError("chengdian1 recognition input must contain valid cluster IDs greater than 0")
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
    from ceshi_with_recognition1 import (
        extract_valid_parameters,
        load_radar_database,
        make_options,
        match_radar_with_database_detailed,
        parse_inputs,
        print_valid_parameter_summary,
        safe_database_model_name,
    )

    toa_seconds = _to_float(native["TOA"]).to_numpy(dtype=float)
    toa_us = toa_seconds * 1_000_000.0
    # 成电1原始“分选+识别”程序在读取 CSV 后固定执行 `CF / 1000`
    # （见 ceshi_with_recognition1.py 中 cf_unsorted = pdw[:, 3] / 1000）。
    # 平台适配层的 native["CF"] 已经按共享规则统一为 MHz；如果这里直接
    # 用 MHz 送入专家库匹配，会比算法自带数据库中的 RF 量级大 1000 倍，
    # 导致大部分簇被判为 Unknown。复用外部分选簇做“仅识别”时也必须保持
    # 与原完整程序一致的 RF 量纲。
    cf = _to_float(native["CF"]).to_numpy(dtype=float) / 1_000.0
    doa = _to_float(native["DOA"]).to_numpy(dtype=float)
    pw = _to_float(native["PW"]).to_numpy(dtype=float)
    pa = _to_float(native["PA"]).to_numpy(dtype=float)

    # 原识别函数按 1..max(label) 遍历，并通过 radar_models[label - 1]
    # 回填型号。外部分选结果的簇 ID 不一定连续，先压缩为连续内部标签，
    # 识别完成后再映射回原始簇 ID，避免标签有缺口时型号错位。
    positive_labels = sorted({int(value) for value in labels.reshape(-1) if int(value) > 0})
    label_to_dense = {label: index for index, label in enumerate(positive_labels, start=1)}
    dense_to_label = {index: label for label, index in label_to_dense.items()}
    dense_labels = np.asarray([label_to_dense.get(int(value), 0) for value in labels.reshape(-1)], dtype=np.int32)

    opt = make_options(cf, doa, pw, 1_000_000.0)
    _, opt = parse_inputs(
        np.array([0.5, 2000, 0.2, 2, 3, 40, 60, 4], dtype=float),
        opt,
        *connect_args,
    )
    del toa_seconds  # 保持与原识别入口相同的中间量命名，当前仅需 toa_us。
    radar_db = load_radar_database(database_file)
    models: dict[int, str] = {}
    print("\n========== 雷达识别 ==========")
    for dense_no in sorted({int(value) for value in dense_labels if int(value) > 0}):
        idx = np.flatnonzero(dense_labels == dense_no)
        if idx.size == 0:
            continue
        order = np.argsort(toa_us[idx], kind="mergesort")
        idx = idx[order]
        valid_params = extract_valid_parameters(
            toa_us[idx],
            cf[idx],
            doa[idx],
            pw[idx],
            pa[idx],
            MinClusterSizeRatio=opt.recognition_min_cluster_ratio,
            EpsPRI=opt.recognition_eps_pri,
            EpsRF=opt.recognition_eps_rf,
            EpsDOA=opt.recognition_eps_doa,
            EpsPW=opt.recognition_eps_pw,
            EpsPA=opt.recognition_eps_pa,
            MinPts=opt.recognition_min_pts,
        )
        matched_id, _, match_details = match_radar_with_database_detailed(
            valid_params, radar_db, opt.recognition_tolerance
        )
        if matched_id <= 0:
            matched_id = _match_with_pri_harmonic_fallback(
                valid_params,
                radar_db,
                opt.recognition_tolerance,
            )

        if matched_id > 0:
            raw_model = safe_database_model_name(radar_db[matched_id - 1], dense_no, opt)
            model_name = _normalize_database_model_name(matched_id, raw_model)
            print(f"Radar {dense_no} 匹配模型: {model_name}")
        else:
            model_name = "Unknown"
            print(f"\nRadar {dense_no} 未匹配到现有数据库模型")
            _display_match_details(match_details)
            print_valid_parameter_summary(valid_params)
        original_label = dense_to_label.get(dense_no)
        if original_label is not None:
            models[original_label] = model_name
    print("=======================================")
    return models


def _valid_param_values(param_data: Any, *, min_value: float | None = None) -> list[float]:
    if param_data is None:
        return []
    arr = np.asarray(param_data, dtype=float)
    if arr.size == 0:
        return []
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    if arr.shape[1] < 3:
        return []
    values: list[float] = []
    for value in arr[:, 2].reshape(-1):
        number = float(value)
        if math.isfinite(number) and (min_value is None or number >= min_value):
            values.append(number)
    return values


def _float_list(value: Any) -> list[float]:
    if value is None:
        return []
    if isinstance(value, np.ndarray):
        items = value.reshape(-1).tolist()
    elif isinstance(value, (list, tuple, set)):
        items = list(value)
    else:
        items = [value]
    result: list[float] = []
    for item in items:
        try:
            number = float(item)
        except Exception:
            continue
        if math.isfinite(number):
            result.append(number)
    return result


def _relative_match(value: float, reference: float, tolerance: float) -> bool:
    if not math.isfinite(value) or not math.isfinite(reference):
        return False
    if abs(reference) <= np.finfo(float).eps:
        return abs(value - reference) <= tolerance
    return abs(value - reference) / abs(reference) <= tolerance


def _pri_harmonic_match(value: float, references: list[float], tolerance: float) -> bool:
    for reference in references:
        if _relative_match(value, reference, tolerance):
            return True
        small = min(abs(value), abs(reference))
        large = max(abs(value), abs(reference))
        if small <= np.finfo(float).eps:
            continue
        ratio = large / small
        harmonic = round(ratio)
        if 2 <= harmonic <= 8 and abs(ratio - harmonic) / harmonic <= tolerance:
            return True
    return False


def _match_with_pri_harmonic_fallback(
    valid_params: dict[str, Any],
    radar_db: list[dict[str, Any]],
    tolerance: float,
) -> int:
    """成电1识别兜底匹配。

    原算法要求每个提取到的 PRI 都直接命中数据库。复用分选簇时偶尔会出现
    极小 PRI（同 TOA 近重复点）或二倍/三倍 PRI；这些值会把本可识别的簇
    判成 Unknown。这里仅在严格匹配失败后启用：过滤 <0.5us 的 PRI，并允许
    PRI 与数据库值存在 2~8 倍谐波关系；PA 在库中缺失时不作为失败条件。
    """
    param_specs = [
        ("PRI", "pri_value"),
        ("RF", "rf_value"),
        ("PW", "pw_value"),
        ("DOA", "doa_value"),
        ("PA", "pa_value"),
    ]
    best_id = 0
    best_score = 0.0
    for index, radar in enumerate(radar_db, start=1):
        score = 0
        total = 0
        all_matched = True
        for param_name, db_field in param_specs:
            detected = _valid_param_values(
                valid_params.get(param_name),
                min_value=0.5 if param_name == "PRI" else None,
            )
            if not detected:
                continue
            db_values = _float_list(radar.get(db_field, []))
            if not db_values:
                if param_name == "PA":
                    continue
                all_matched = False
                break
            total += 1
            if param_name == "PRI":
                matched = all(_pri_harmonic_match(value, db_values, tolerance) for value in detected)
            else:
                matched = all(
                    any(_relative_match(value, db_value, tolerance) for db_value in db_values)
                    for value in detected
                )
            if matched:
                score += 1
            else:
                all_matched = False
                break
        current = score / max(total, 1)
        if all_matched and total > 0 and current >= 0.8 and current > best_score:
            best_score = current
            best_id = index
    return best_id


def _display_match_details(match_details: dict[str, Any]) -> None:
    for param_name in ("PRI", "RF", "PW", "DOA", "PA"):
        detail = match_details.get(param_name, {}) if match_details else {}
        if not detail.get("detected"):
            continue
        print(
            f"  {param_name}: detected={detail.get('detected_values', [])}, "
            f"db={detail.get('db_values', [])}, {detail.get('reason', '')}"
        )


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


if __name__ == "__main__":
    result = run(json.loads(sys.stdin.read()))
    print(json.dumps(result, ensure_ascii=False))
