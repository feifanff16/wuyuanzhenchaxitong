"""分选准确率平台层统一计算。

公式（todo #2 要求）：
- 每个预测簇（emitter_cluster_id）里数量最多的脉冲对应的真值辐射源 id
  视为该簇的辐射源 id（多数投票 / majority vote）。
- accuracy = 脉冲 id 正确的数量 / 总脉冲数。

真值列优先级（大小写、空格不敏感）：
    RadarID > radar_id > true_label > emitter_id

真值获取方式（两种，自动 fallback）：
1. 输出 CSV 里直接含真值列（算法透传）—— 同行对齐，零成本。
2. 输出 CSV 的 pulse_index 与输入 CSV 行号一一对应 —— 按 pulse_index 关联。

由于各算法在 _prepare_* 阶段做 dropna + reset_index，pulse_index 不一定等于
原始行号，因此推荐算法在输出 CSV 中透传真值列（xidian 算法已经这么做）。
本函数优先走方式 1，方式 2 作为兜底。
"""

from __future__ import annotations

import csv
import math
import re
import tempfile
from pathlib import Path
from typing import Any, Optional

# 不依赖 numpy/pandas/scikit-learn，纯标准库实现，避免环境差异。


# 真值列候选名（按优先级，匹配时统一去空格 + 小写）。
TRUTH_COLUMN_CANDIDATES = ["RadarID", "radar_id", "true_label", "emitter_id"]
CLUSTER_COLUMN_CANDIDATES = [
    "emitter_cluster_id",
    "SortLabel",
    "sort_label",
    "cluster_id",
    "ID",
    "label",
]
TRUTH_NAME_COLUMN_CANDIDATES = [
    "dakd ID",
    "dzkd ID",
    "dzkd_id",
    "dzkdgl ID",
    "RadarModel",
    "radar_model",
    "model_name",
]
NOISE_CLUSTER_IDS = {"0", "ec_0", "ec_000", "noise"}
UNKNOWN_MODEL_NAMES = {"", "unknown", "unclassified", "未知", "未识别", "none", "null", "nan"}
MODEL_NAME_ALIASES = {
    # 成电1原始库中存在的明显错别字；平台指标按已发布型号库名称归一。
    "DAKD-舰载6": "DZKD-舰载6",
    "DCKD-舰载3": "DZKD-舰载3",
}
UNIFIED_SORTING_METRIC_KEYS = (
    "accuracy",
    "sorting_rate",
    "majority_vote_accuracy",
    "correct_pulses",
    "total_pulses",
    "utilization",
    "pulse_utilization",
    "true_cluster_count",
    "pred_cluster_count",
    "has_truth",
    "truth_source",
    "per_cluster_majority",
)


def _norm(name: str) -> str:
    return (name or "").strip().lower().replace(" ", "")


def _find_truth_column(fieldnames: list[str]) -> Optional[str]:
    """在 fieldnames 里找真值列。返回原始列名（保留大小写），找不到返回 None。"""
    norm_map = {_norm(fn): fn for fn in fieldnames}
    for candidate in TRUTH_COLUMN_CANDIDATES:
        original = norm_map.get(_norm(candidate))
        if original:
            return original
    return None


def _normalize_truth_id(value: Any) -> Optional[int | float | str]:
    """规范化真值 ID；数值保留数值语义，其他非空 ID 保留为文本。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "null", "未知"}:
        return None
    try:
        number = float(text)
        if not math.isfinite(number):
            return None
        return int(number) if number.is_integer() else number
    except (TypeError, ValueError):
        return text


def _truth_sort_key(value: int | float | str) -> tuple[int, float, str]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return (0, float(value), "")
    return (1, 0.0, str(value))


def _is_noise_cluster(value: Any) -> bool:
    normalized = _normalize_cluster_id(value)
    return not normalized or str(value or "").strip().lower() in NOISE_CLUSTER_IDS or normalized == "0"


def _normalize_cluster_id(value: Any) -> str:
    """把各算法簇 ID 规范为可比较形式。

    例如：EC_001 / ec-1 / 01 / 1.0 都规范为 "1"；非数字簇名保留为小写文本。
    """
    text = str(value or "").strip()
    if not text:
        return ""
    if text.lower() in NOISE_CLUSTER_IDS:
        return ""
    digits: list[str] = []
    for char in text:
        if char.isdigit():
            digits.append(char)
        elif digits:
            break
    if digits:
        try:
            return str(int("".join(digits)))
        except ValueError:
            pass
    return text.lower()


def _truth_label_text(value: Any) -> Optional[str]:
    """识别准确率用的真值标签文本；0/空值视为无有效真值。"""
    truth = _normalize_truth_id(value)
    if truth is None:
        return None
    if isinstance(truth, (int, float)) and not isinstance(truth, bool):
        if float(truth) == 0.0:
            return None
        return str(int(truth)) if float(truth).is_integer() else format(float(truth), ".12g")
    text = str(truth).strip()
    if not text or text == "0":
        return None
    return text


def _normalize_model_name_for_metrics(value: Any) -> str:
    text = str(value or "").strip()
    return MODEL_NAME_ALIASES.get(text, text)


def _parse_pulse_index(value: Any) -> Optional[int]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or not number.is_integer():
        return None
    return int(number)


def _read_csv_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """读 CSV，返回 (fieldnames, rows)。失败返回 ([], [])。"""
    if not path.exists():
        return [], []
    rows: list[dict[str, str]] = []
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        fieldnames = list(reader.fieldnames or [])
        for row in reader:
            rows.append(row)
    return fieldnames, rows


def _find_column(fieldnames: list[str], candidates: list[str]) -> Optional[str]:
    norm_map = {_norm(field): field for field in fieldnames}
    for candidate in candidates:
        original = norm_map.get(_norm(candidate))
        if original:
            return original
    return None


def enrich_sorting_output_truth(
    input_csv: Path | str,
    sorting_output_csv: Path | str,
) -> dict[str, Any]:
    """把可可靠对齐的输入真值写入分选结果，供后续识别指标使用。

    已含有效真值的分选结果保持原样。存在 ``pulse_index`` 时只接受能够明确
    判定为 0 基或 1 基的索引；没有索引时，仅在输入输出行数完全相等时按行对齐。
    """
    input_path = Path(input_csv)
    output_path = Path(sorting_output_csv)
    input_fields, input_rows = _read_csv_rows(input_path)
    output_fields, output_rows = _read_csv_rows(output_path)

    output_truth_column = _find_truth_column(output_fields)
    existing_truth_rows = (
        sum(
            _normalize_truth_id(row.get(output_truth_column)) is not None
            for row in output_rows
        )
        if output_truth_column
        else 0
    )
    if existing_truth_rows:
        return {
            "has_truth": True,
            "truth_source": "output_csv",
            "truth_rows": existing_truth_rows,
        }

    input_truth_column = _find_truth_column(input_fields)
    if not input_truth_column:
        return {"has_truth": False, "truth_source": "none", "truth_rows": 0}
    if not output_fields or not output_rows or not input_rows:
        return {"has_truth": False, "truth_source": "empty_csv", "truth_rows": 0}

    source_indexes: list[int]
    truth_source: str
    if "pulse_index" in output_fields:
        pulse_indexes = [_parse_pulse_index(row.get("pulse_index")) for row in output_rows]
        if any(index is None for index in pulse_indexes):
            return {"has_truth": False, "truth_source": "invalid_pulse_index", "truth_rows": 0}

        indexes = [int(index) for index in pulse_indexes if index is not None]
        input_count = len(input_rows)
        zero_based = all(0 <= index < input_count for index in indexes)
        one_based = all(1 <= index <= input_count for index in indexes)
        if zero_based and not one_based:
            source_indexes = indexes
            truth_source = "input_csv_pulse_index_zero_based"
        elif one_based and not zero_based:
            source_indexes = [index - 1 for index in indexes]
            truth_source = "input_csv_pulse_index_one_based"
        else:
            return {
                "has_truth": False,
                "truth_source": "ambiguous_pulse_index" if zero_based and one_based else "out_of_range_pulse_index",
                "truth_rows": 0,
            }
    elif len(output_rows) == len(input_rows):
        source_indexes = list(range(len(output_rows)))
        truth_source = "input_csv_row_order"
    else:
        return {"has_truth": False, "truth_source": "row_count_mismatch", "truth_rows": 0}

    input_name_column = _find_column(input_fields, TRUTH_NAME_COLUMN_CANDIDATES)
    output_name_column = _find_column(output_fields, TRUTH_NAME_COLUMN_CANDIDATES)
    result_fields = list(output_fields)
    result_truth_column = "RadarID"
    if result_truth_column not in result_fields:
        result_fields.append(result_truth_column)
    result_name_column: Optional[str] = None
    if input_name_column:
        result_name_column = output_name_column or "dakd ID"
        if result_name_column not in result_fields:
            result_fields.append(result_name_column)

    enriched_rows: list[dict[str, str]] = []
    truth_rows = 0
    for output_row, source_index in zip(output_rows, source_indexes):
        result_row = dict(output_row)
        input_row = input_rows[source_index]
        truth_value = str(input_row.get(input_truth_column, "") or "").strip()
        result_row[result_truth_column] = truth_value
        if _normalize_truth_id(truth_value) is not None:
            truth_rows += 1
        if result_name_column and input_name_column:
            result_row[result_name_column] = str(input_row.get(input_name_column, "") or "").strip()
        enriched_rows.append(result_row)

    if not truth_rows:
        return {"has_truth": False, "truth_source": "no_valid_truth", "truth_rows": 0}

    temp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8-sig",
            newline="",
            dir=output_path.parent,
            prefix=f".{output_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as target:
            temp_path = Path(target.name)
            writer = csv.DictWriter(target, fieldnames=result_fields)
            writer.writeheader()
            writer.writerows(enriched_rows)
        temp_path.replace(output_path)
    finally:
        if temp_path and temp_path.exists():
            temp_path.unlink()

    return {"has_truth": True, "truth_source": truth_source, "truth_rows": truth_rows}


def compute_unified_sorting_metrics(
    input_csv: Path | str,
    output_csv: Path | str,
    total_pulses: Optional[int] = None,
) -> dict[str, Any]:
    """计算平台层统一的分选指标。

    Args:
        input_csv: 原始输入 CSV（含真值列 RadarID 等）。
        output_csv: 算法分选输出 CSV（含 pulse_index、emitter_cluster_id；
                    若也含真值列则优先用其对齐）。
        total_pulses: 总脉冲数（用于 acc 分母）。None 时用输入 CSV 行数。

    Returns:
        dict，包含：
        - has_truth: 是否找到真值列（False 时其他指标为 None）
        - accuracy / sorting_rate / majority_vote_accuracy: 多数投票准确率
        - correct_pulses / total_pulses: 正确脉冲数 / 总脉冲数
        - utilization: 脉冲利用率（输出脉冲数 / 总脉冲数）
        - true_cluster_count / pred_cluster_count: 真值簇数 / 预测簇数
        - per_cluster_majority: {预测簇id: {truth_id, count, total}} 每簇的多数投票明细
        - truth_source: "output_csv" | "input_csv_aligned" | "none"  真值来源
    """
    input_path = Path(input_csv)
    output_path = Path(output_csv)

    in_fields, in_rows = _read_csv_rows(input_path)
    out_fields, out_rows = _read_csv_rows(output_path)
    if total_pulses is None:
        total_pulses = len(in_rows)
    total_pulses = max(0, int(total_pulses))

    # 只接受能严格映射回原始输入的 pulse_index；同一脉冲只采用首次有效输出。
    valid_index_upper_bound = min(len(in_rows), total_pulses)
    unique_outputs: list[tuple[dict[str, str], int]] = []
    seen_indexes: set[int] = set()
    for row in out_rows:
        cluster = str(row.get("emitter_cluster_id", "") or "").strip()
        if not cluster:
            continue
        pulse_index = _parse_pulse_index(row.get("pulse_index"))
        if pulse_index is None or not 0 <= pulse_index < valid_index_upper_bound:
            continue
        if pulse_index in seen_indexes:
            continue
        seen_indexes.add(pulse_index)
        unique_outputs.append((row, pulse_index))

    pred_clusters = {
        str(row.get("emitter_cluster_id", "")).strip()
        for row, _ in unique_outputs
        if not _is_noise_cluster(row.get("emitter_cluster_id"))
    }
    pred_cluster_count = len(pred_clusters)
    utilized_pulses = sum(
        1 for row, _ in unique_outputs
        if not _is_noise_cluster(row.get("emitter_cluster_id"))
    )
    utilization = float(utilized_pulses / total_pulses) if total_pulses else 0.0

    # === 方式 1：输出 CSV 直接含真值列 ===
    truth_col_in_output = _find_truth_column(out_fields)
    paired: list[tuple[int | float | str, str]] = []
    truth_source = "none"

    output_truth_available = bool(
        truth_col_in_output
        and any(_normalize_truth_id(row.get(truth_col_in_output)) is not None for row, _ in unique_outputs)
    )
    truth_col_in_input = _find_truth_column(in_fields) if in_fields else None
    input_truth_by_index: dict[int, int | float | str] = {}
    if truth_col_in_input:
        for idx, row in enumerate(in_rows):
            truth = _normalize_truth_id(row.get(truth_col_in_input))
            if truth is not None:
                input_truth_by_index[idx] = truth

    if output_truth_available and truth_col_in_output:
        truth_source = "output_csv"
        for row, _ in unique_outputs:
            truth = _normalize_truth_id(row.get(truth_col_in_output))
            cluster = str(row.get("emitter_cluster_id", "") or "").strip()
            if truth is not None and cluster and not _is_noise_cluster(cluster):
                paired.append((truth, cluster))
    elif input_truth_by_index:
        # === 方式 2：按 pulse_index 关联回输入 CSV 的真值列 ===
        truth_source = "input_csv_aligned"
        for row, pulse_index in unique_outputs:
            cluster = str(row.get("emitter_cluster_id", "") or "").strip()
            if pulse_index is None or _is_noise_cluster(cluster):
                continue
            truth = input_truth_by_index.get(pulse_index)
            if truth is not None:
                paired.append((truth, cluster))

    has_truth = output_truth_available or bool(input_truth_by_index)
    if not has_truth:
        return {
            "has_truth": False,
            "truth_source": truth_source,
            "accuracy": None,
            "sorting_rate": None,
            "majority_vote_accuracy": None,
            "correct_pulses": None,
            "total_pulses": int(total_pulses),
            "utilization": utilization,
            "pulse_utilization": utilization,
            "true_cluster_count": None,
            "pred_cluster_count": pred_cluster_count,
            "per_cluster_majority": {},
        }

    # === 多数投票：每个预测簇 -> 出现次数最多的真值 id ===
    # cluster_id -> {truth_id: count}
    cluster_truth_counts: dict[str, dict[int | float | str, int]] = {}
    for truth, cluster in paired:
        cluster_truth_counts.setdefault(cluster, {})
        cluster_truth_counts[cluster][truth] = cluster_truth_counts[cluster].get(truth, 0) + 1

    # cluster_id -> (多数真值id, 该簇总脉冲数, 多数脉冲数)
    cluster_majority: dict[str, dict[str, Any]] = {}
    for cluster, counts in cluster_truth_counts.items():
        majority_truth = min(counts, key=lambda truth: (-counts[truth], _truth_sort_key(truth)))
        cluster_total = sum(counts.values())
        cluster_majority[cluster] = {
            "truth_id": majority_truth,
            "count": counts[majority_truth],
            "total": cluster_total,
            "purity": float(counts[majority_truth] / cluster_total) if cluster_total else 0.0,
        }

    # acc = 正确脉冲数 / 总脉冲数（分母用 total_pulses，即原始输入总数）
    correct_pulses = sum(info["count"] for info in cluster_majority.values())
    accuracy = float(correct_pulses / total_pulses) if total_pulses else 0.0

    available_truth_ids = set(input_truth_by_index.values()) if truth_source == "input_csv_aligned" else {truth for truth, _ in paired}
    true_cluster_count = len(available_truth_ids)

    return {
        "has_truth": True,
        "truth_source": truth_source,
        "accuracy": accuracy,
        "sorting_rate": accuracy,  # 前端 accuracyText 第一优先级字段
        "majority_vote_accuracy": accuracy,
        "correct_pulses": int(correct_pulses),
        "total_pulses": int(total_pulses),
        "utilization": utilization,
        "pulse_utilization": utilization,
        "true_cluster_count": true_cluster_count,
        "pred_cluster_count": pred_cluster_count,
        "per_cluster_majority": {k: {kk: vv for kk, vv in v.items()} for k, v in cluster_majority.items()},
    }


def build_missing_sorting_metrics(reason: str = "unavailable") -> dict[str, Any]:
    """构造计算异常时的平台规范缺失态。"""
    return {
        "has_truth": False,
        "truth_source": "none",
        "accuracy": None,
        "sorting_rate": None,
        "majority_vote_accuracy": None,
        "correct_pulses": 0,
        "total_pulses": 0,
        "utilization": 0.0,
        "pulse_utilization": 0.0,
        "true_cluster_count": None,
        "pred_cluster_count": 0,
        "per_cluster_majority": {},
        "_reason": reason,
    }


def _empty_metrics(reason: str) -> dict[str, Any]:
    return build_missing_sorting_metrics(reason)


def merge_unified_metrics(algorithm_metrics: dict, unified: dict) -> dict:
    """把平台统一指标合并进算法返回的 metrics 字典。

    平台规范字段始终覆盖算法同名字段；算法值移入 algorithm_reported_* 诊断字段。
    """
    merged = dict(algorithm_metrics or {})
    if not unified:
        return merged

    # 保留算法自报同名值作为诊断；平台值（包括缺真值时的 None）始终覆盖展示字段。
    for key in UNIFIED_SORTING_METRIC_KEYS:
        diagnostic_key = f"algorithm_reported_{key}"
        if key in merged and diagnostic_key not in merged:
            merged[diagnostic_key] = merged[key]
        if key in unified:
            merged[key] = unified[key]

    if unified.get("has_truth"):
        merged["unified_accuracy_source"] = unified.get("truth_source")

    return merged


# ── 识别准确率统一计算 ──────────────────────────────────────────────

UNIFIED_RECOGNITION_METRIC_KEYS = (
    "accuracy",
    "recognition_accuracy",
    "recognition_rate",
    "correct_pulses",
    "total_pulses",
    "correct_emitters",
    "total_emitters",
    "has_truth",
    "truth_source",
)


def compute_unified_recognition_metrics(
    sorting_output_csv: Path | str,
    recognition_output_csv: Path | str,
) -> dict[str, Any]:
    """计算平台层统一的识别准确率。

    公式（按脉冲级真值统计）：
    1. 从分选结果（sorting_output_csv）读取每个脉冲所属簇及其真值 RadarID。
    2. 从识别结果（recognition_output_csv）读取每个预测簇的识别型号。
    3. 对于每个预测簇，统计该簇内“真值 == 识别型号”的脉冲数记为正确脉冲数。
    4. recognition_accuracy = correct_pulses / total_pulses。

    真值优先来自分选结果中的逐脉冲 RadarID；这样即使分选簇内有混杂脉冲，
    识别准确率也会按脉冲级真实归属计算。

    Args:
        sorting_output_csv: 分选结果 CSV（含 emitter_cluster_id + RadarID 真值列）。
        recognition_output_csv: 识别结果 CSV（含 emitter_cluster_id + radar_type）。

    Returns:
        dict，含 recognition_accuracy / correct_emitters / total_emitters 等。
    """
    sorting_path = Path(sorting_output_csv)
    recognition_path = Path(recognition_output_csv)

    if not sorting_path.exists() or not recognition_path.exists():
        return _missing_recognition_metrics("file_missing")

    # 1. 从分选结果读取逐脉冲真值，并同时准备簇级真值（用于诊断）
    sort_fields, sort_rows = _read_csv_rows(sorting_path)
    truth_col = _find_truth_column(sort_fields)
    if not truth_col:
        return _missing_recognition_metrics("no_truth_in_sorting")
    truth_cluster_col = _find_column(sort_fields, CLUSTER_COLUMN_CANDIDATES)
    if not truth_cluster_col:
        return _missing_recognition_metrics("no_cluster_in_sorting")

    cluster_truth: dict[str, dict[str, int]] = {}
    for row in sort_rows:
        cluster = _normalize_cluster_id(row.get(truth_cluster_col))
        if not cluster:
            continue
        truth = _truth_label_text(row.get(truth_col))
        if truth is None:
            continue
        cluster_truth.setdefault(cluster, {})
        cluster_truth[cluster][truth] = cluster_truth[cluster].get(truth, 0) + 1

    # 每个预测簇的真值型号 = 簇内数量最多的 RadarID（仅用于簇级诊断）
    cluster_true_label: dict[str, str] = {}
    for cluster, counts in cluster_truth.items():
        majority = min(counts, key=lambda t: (-counts[t], _truth_sort_key(t)))
        cluster_true_label[cluster] = majority

    if not cluster_true_label:
        return _missing_recognition_metrics("no_valid_clusters")

    # 2. 从识别结果读每个簇的预测型号
    rec_fields, rec_rows = _read_csv_rows(recognition_path)
    pred_cluster_col = _find_column(rec_fields, CLUSTER_COLUMN_CANDIDATES)
    if not pred_cluster_col:
        return _missing_recognition_metrics("no_cluster_in_recognition")
    cluster_pred_label: dict[str, str] = {}
    cluster_pred_radar_id: dict[str, str] = {}
    for row in rec_rows:
        cluster = _normalize_cluster_id(row.get(pred_cluster_col))
        pred = _normalize_model_name_for_metrics(row.get("radar_type", ""))
        pred_id = _truth_label_text(row.get("predicted_radar_id")) or ""
        if cluster:
            if pred:
                cluster_pred_label[cluster] = pred
            if pred_id:
                cluster_pred_radar_id[cluster] = pred_id

    # 型号名映射：真值 RadarID 是数字（如 4），预测 radar_type 可能是中文型号名（如 DZKD-舰载1）
    # 需要从分选结果的 dakd ID 列建立 数字→型号名 映射
    id_name_counts: dict[str, dict[str, int]] = {}
    name_col = _find_column(sort_fields, TRUTH_NAME_COLUMN_CANDIDATES)
    for row in sort_rows:
        radar_id = _truth_label_text(row.get(truth_col))
        if name_col and radar_id:
            name = _normalize_model_name_for_metrics(row.get(name_col, ""))
            if name and name.strip().lower() not in UNKNOWN_MODEL_NAMES:
                id_name_counts.setdefault(radar_id, {})
                id_name_counts[radar_id][name] = id_name_counts[radar_id].get(name, 0) + 1
    id_to_name: dict[str, str] = {}
    for radar_id, counts in id_name_counts.items():
        id_to_name[radar_id] = min(counts, key=lambda name: (-counts[name], name))

    # 尝试匹配：如果预测型号名在 id_to_name 的值里，找到对应的 ID
    name_to_id = {v: k for k, v in id_to_name.items()} if id_to_name else {}

    def _predicted_matches_truth(pred_label: str, pred_radar_id: str, truth_label: str) -> bool:
        true_name = id_to_name.get(truth_label, truth_label)
        if pred_radar_id:
            return pred_radar_id == truth_label
        return (
            pred_label == true_name
            or pred_label == truth_label
            or name_to_id.get(pred_label) == truth_label
        )

    correct_pulses = 0
    total_pulses = 0
    correct_emitters = 0
    total_emitters = 0
    per_cluster: dict[str, Any] = {}

    # 按脉冲级真值统计
    for cluster, counts in cluster_truth.items():
        total_emitters += 1
        pulses = sum(counts.values())
        total_pulses += pulses

        pred_label = cluster_pred_label.get(cluster, "")
        pred_radar_id = cluster_pred_radar_id.get(cluster, "")
        majority_truth = cluster_true_label[cluster]
        true_name = id_to_name.get(majority_truth, majority_truth)
        cluster_correct_pulses = 0
        for truth_label, count in counts.items():
            if _predicted_matches_truth(pred_label, pred_radar_id, str(truth_label)):
                cluster_correct_pulses += count
        is_correct = _predicted_matches_truth(pred_label, pred_radar_id, majority_truth)
        has_prediction = bool(pred_radar_id or (pred_label and pred_label != "未知"))
        if has_prediction and is_correct:
            correct_emitters += 1
        correct_pulses += cluster_correct_pulses

        per_cluster[cluster] = {
            "true_label": majority_truth,
            "true_name": true_name,
            "pred_label": pred_label,
            "predicted_radar_id": pred_radar_id,
            "correct": is_correct,
            "pulse_count": pulses,
            "correct_pulses": cluster_correct_pulses,
        }

    accuracy = float(correct_pulses / total_pulses) if total_pulses else 0.0

    return {
        "has_truth": True,
        "truth_source": "sorting_csv_pulse_truth",
        "accuracy": accuracy,
        "recognition_accuracy": accuracy,
        "recognition_rate": accuracy,
        "correct_emitters": int(correct_emitters),
        "total_emitters": int(total_emitters),
        "correct_pulses": int(correct_pulses),
        "total_pulses": int(total_pulses),
        "per_cluster_result": per_cluster,
    }


def _missing_recognition_metrics(reason: str) -> dict[str, Any]:
    return {
        "has_truth": False,
        "truth_source": reason,
        "accuracy": None,
        "recognition_accuracy": None,
        "recognition_rate": None,
        "correct_pulses": 0,
        "total_pulses": 0,
        "correct_emitters": 0,
        "total_emitters": 0,
    }


def merge_unified_recognition_metrics(
    algorithm_metrics: dict, unified: dict
) -> dict:
    """把平台统一识别指标合并进算法返回的 metrics 字典。"""
    merged = dict(algorithm_metrics or {})
    if not unified:
        return merged
    for key in UNIFIED_RECOGNITION_METRIC_KEYS:
        diagnostic_key = f"algorithm_reported_{key}"
        if key in merged and diagnostic_key not in merged:
            merged[diagnostic_key] = merged[key]
        if key in unified:
            merged[key] = unified[key]
    if unified.get("has_truth"):
        merged["unified_recognition_source"] = unified.get("truth_source")
    return merged
