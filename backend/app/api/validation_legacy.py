"""Compatibility APIs for the embedded 4.6UI validation pages.

The original validation UI called a Node/Express service on port 3000. These
endpoints keep that old HTTP shape but execute algorithms through this
platform's plugin/lab mechanism.
"""

from __future__ import annotations

import csv
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from app.api.lab import _csv_preview, _load_manifest, _registry_params, _run_python_plugin
from app.core.auth import get_current_user, require_admin
from app.core.config import settings
from app.core.database import SessionLocal
from app.models.user import User
from app.services.recognition_normalization import (
    apply_radar_library_binding,
    bind_published_radar_library,
    normalize_recognition_output,
)
from app.utils.algorithm_registry import AlgorithmRegistry
from app.utils.id_gen import gen_id
from app.schemas.validation_legacy import (
    LegacyCleanResponse,
    LegacyRecognizeResponse,
    LegacySortResponse,
    LegacyUploadResponse,
)

router = APIRouter(
    prefix="/api",
    tags=["验证系统兼容"],
    # 这组端点会跑算法子进程消耗服务器资源，与 /api/lab 一样属于"算法参数实验"性质，
    # 仅管理员可用；前端也只在 /verification/* (requireAdmin) 页面调用。
    dependencies=[Depends(require_admin)],
)


class LegacySortRequest(BaseModel):
    algorithm: str | None = None
    params: dict[str, Any] | None = None


def _project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _legacy_root(user: User) -> Path:
    root = Path(settings.STORAGE_ROOT) / "validation_legacy" / str(user.user_id)
    root.mkdir(parents=True, exist_ok=True)
    return root


def _active_algorithm_id(algorithm_type: str) -> str:
    registry = AlgorithmRegistry(Path(settings.ALGORITHM_ROOT))
    algorithm_id = registry.active_id(algorithm_type)
    if not algorithm_id:
        raise HTTPException(400, f"no active {algorithm_type} algorithm configured")
    return algorithm_id


def _resolve_legacy_algorithm_id(algorithm_type: str, legacy_algorithm: str | None = None) -> str:
    key = (legacy_algorithm or "").strip().lower()
    registry = AlgorithmRegistry(Path(settings.ALGORITHM_ROOT))
    if algorithm_type == "sorting" and key in {"xidian", "xidian_sorting", "real_time_signal_sorting"}:
        for algorithm_id in ("xidian_sorting", "real_time_signal_sorting_v1"):
            plugin = registry.plugins.get(algorithm_id)
            if plugin and plugin.algorithm_type == "sorting":
                return algorithm_id
        for plugin in registry.plugins.values():
            if plugin.algorithm_type == "sorting" and plugin.path.name == "real_time_signal_sorting":
                return plugin.algorithm_id
        raise HTTPException(400, "xidian sorting algorithm is not registered")
    if algorithm_type == "sorting" and key in {"chengdian2", "cd2", "uestc2", "chengdian2_sorting"}:
        plugin = registry.plugins.get("chengdian2_sorting_v1")
        if plugin and plugin.algorithm_type == "sorting":
            return plugin.algorithm_id
        raise HTTPException(400, "chengdian2 sorting algorithm is not registered")
    if algorithm_type == "sorting" and key in {"chengdian1", "cd1", "uestc1", "chengdian1_sorting"}:
        plugin = registry.plugins.get("chengdian1_sorting_v1")
        if plugin and plugin.algorithm_type == "sorting":
            return plugin.algorithm_id
        raise HTTPException(400, "chengdian1 sorting algorithm is not registered")
    if algorithm_type == "sorting" and key in {"zhongshan", "sysu", "zhongshan_sorting", "sysu_sorting"}:
        plugin = registry.plugins.get("zhongshan_sorting_v1")
        if plugin and plugin.algorithm_type == "sorting":
            return plugin.algorithm_id
        raise HTTPException(400, "zhongshan sorting algorithm is not registered")
    if algorithm_type == "recognition" and key in {
        "xidian",
        "xidian_recognition",
        "xidian_cnn_transformer_identify",
    }:
        plugin = registry.plugins.get("xidian_cnn_transformer_identify")
        if plugin and plugin.algorithm_type == "recognition":
            return plugin.algorithm_id
        raise HTTPException(400, "xidian recognition algorithm is not registered")
    if algorithm_type == "recognition" and key in {"chengdian2", "cd2", "uestc2", "chengdian2_recognition"}:
        plugin = registry.plugins.get("chengdian2_recognition_v1")
        if plugin and plugin.algorithm_type == "recognition":
            return plugin.algorithm_id
        raise HTTPException(400, "chengdian2 recognition algorithm is not registered")
    if algorithm_type == "recognition" and key in {"chengdian1", "cd1", "uestc1", "chengdian1_recognition"}:
        plugin = registry.plugins.get("chengdian1_recognition_v1")
        if plugin and plugin.algorithm_type == "recognition":
            return plugin.algorithm_id
        raise HTTPException(400, "chengdian1 recognition algorithm is not registered")
    if algorithm_type == "recognition" and key in {"zhongshan", "sysu", "zhongshan_recognition", "sysu_recognition"}:
        plugin = registry.plugins.get("zhongshan_recognition_v1")
        if plugin and plugin.algorithm_type == "recognition":
            return plugin.algorithm_id
        raise HTTPException(400, "zhongshan recognition algorithm is not registered")
    return _active_algorithm_id(algorithm_type)


def _run_lab_algorithm(
    algorithm_type: str,
    input_path: Path,
    params: dict[str, Any] | None,
    user: User,
    legacy_algorithm: str | None = None,
) -> dict[str, Any]:
    algorithm_id = _resolve_legacy_algorithm_id(algorithm_type, legacy_algorithm)
    plugin_dir, manifest = _load_manifest(algorithm_id)
    merged_params = dict(manifest.get("params", {}) or {})
    merged_params.update(_registry_params(algorithm_id))
    if params:
        merged_params.update(params)
    radar_library_binding = None
    if algorithm_type == "recognition":
        db = SessionLocal()
        try:
            radar_library_binding = bind_published_radar_library(db)
        finally:
            db.close()
        merged_params = apply_radar_library_binding(merged_params, radar_library_binding)

    run_id = gen_id("LEGACY")
    run_dir = Path(settings.STORAGE_ROOT) / "lab_runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    copied_input = run_dir / input_path.name
    shutil.copyfile(input_path, copied_input)
    (run_dir / "params.json").write_text(json.dumps(merged_params, ensure_ascii=False, indent=2), encoding="utf-8")

    runtime = manifest.get("runtime", "python")
    if runtime == "remote_agent":
        raise HTTPException(501, "legacy compatibility endpoints do not run remote_agent algorithms yet")
    if runtime not in {"python", "plugin"}:
        raise HTTPException(400, f"runtime {runtime!r} is not supported")

    started_at = datetime.now(timezone.utc)
    result = _run_python_plugin(plugin_dir, manifest, run_dir, copied_input, merged_params)
    if algorithm_type == "recognition" and radar_library_binding is not None:
        output_value = result.get("output_file")
        if output_value:
            db = SessionLocal()
            try:
                normalized = normalize_recognition_output(
                    db,
                    Path(str(output_value)),
                    algorithm_id,
                    radar_library_binding,
                )
            finally:
                db.close()
            result.update(
                {
                    "output_file": str(normalized.output_file),
                    "raw_output_file": str(normalized.raw_output_file),
                    "radar_library_version_id": radar_library_binding.version_id,
                    "radar_library_version": radar_library_binding.version_no,
                    "mapped_count": normalized.mapped_count,
                    "recognized_model_count": normalized.recognized_model_count,
                    "unknown_count": normalized.unknown_count,
                }
            )
    meta = {
        "run_id": run_id,
        "algorithm_id": algorithm_id,
        "algorithm_type": algorithm_type,
        "runtime": runtime,
        "status": "success",
        "started_at": started_at.isoformat(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "run_dir": str(run_dir),
        "params": merged_params,
    }
    (run_dir / "run.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {**meta, **result}


def _count_csv_rows(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        return max(0, sum(1 for _ in source) - 1)


def _num(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce")


def _first_column(df: pd.DataFrame, candidates: list[str]) -> str | None:
    normalized = {str(column).strip().lower(): column for column in df.columns}
    for candidate in candidates:
        column = normalized.get(candidate.lower())
        if column is not None:
            return column
    return None


def _maybe_hz_to_mhz(values: pd.Series) -> pd.Series:
    numeric = _num(values)
    sample = numeric.dropna().abs()
    if not sample.empty and sample.median() > 100000:
        return numeric / 1_000_000.0
    return numeric


def _maybe_seconds_to_us(values: pd.Series) -> pd.Series:
    numeric = _num(values)
    sample = numeric.dropna().abs()
    if not sample.empty and sample.median() < 100:
        return numeric * 1_000_000.0
    return numeric


def _maybe_toa_to_us(values: pd.Series, source_column: str) -> pd.Series:
    numeric = _num(values)
    text = str(source_column or "").strip().lower().replace("μ", "u").replace("µ", "u")
    if "ns" in text or "纳秒" in text:
        return numeric / 1_000.0
    if "ms" in text or "毫秒" in text:
        return numeric * 1_000.0
    if "us" in text or "微秒" in text:
        return numeric
    if "(s" in text or text.endswith("_s") or text.endswith(" seconds") or "秒" in text:
        return numeric * 1_000_000.0
    sample = numeric.dropna().abs()
    # Generic TOA in original algorithm files is seconds (e.g. 0.000093).
    # Already-standardized toa_us is usually tens/hundreds of microseconds.
    if not sample.empty and sample.median() < 1:
        return numeric * 1_000_000.0
    return numeric


def _maybe_pulse_width_to_us(values: pd.Series, source_column: str) -> pd.Series:
    numeric = _num(values)
    text = str(source_column or "").strip().lower().replace("μ", "u").replace("µ", "u")
    if "ns" in text or "纳秒" in text:
        return numeric / 1_000.0
    if "ms" in text or "毫秒" in text:
        return numeric * 1_000.0
    if "us" in text or "微秒" in text:
        return numeric
    if "(s" in text or text.endswith("_s") or text.endswith(" seconds") or "秒" in text:
        return numeric * 1_000_000.0
    sample = numeric.dropna().abs()
    # Generic "PW" columns in the bundled PDW data are already in microseconds
    # (e.g. 0.7, 14). Only very small values are likely seconds.
    if not sample.empty and sample.median() < 0.01:
        return numeric * 1_000_000.0
    return numeric


def _standardize_legacy_csv(source: Path, target: Path, include_cluster: bool = False) -> Path:
    df = pd.read_csv(source, encoding="utf-8-sig")
    mapping = {
        "pulse_index": _first_column(df, ["pulse_index", "pulse_id", "PulseIndex", "序号"]),
        "toa_us": _first_column(df, ["toa_us", "TOA", "toa", "到达时间"]),
        "rf_MHz": _first_column(df, ["rf_MHz", "RF", "CF", "rf", "载频"]),
        "pw_us": _first_column(df, ["pw_us", "PW", "pw", "脉宽"]),
        "pa_dBm": _first_column(df, ["pa_dBm", "PA", "pa", "幅度"]),
        "doa_deg": _first_column(df, ["doa_deg", "DOA", "doa", "方位"]),
        "emitter_cluster_id": _first_column(df, ["emitter_cluster_id", "dzkdgl ID", "dzkdgl_id", "ID", "cluster_id", "SortLabel", "label"]),
        "confidence": _first_column(df, ["confidence", "置信度"]),
        "truth_label": _first_column(df, ["RadarID", "radar_id", "true_label", "trueLabel", "emitter_id"]),
    }
    required = ["toa_us", "rf_MHz", "pw_us", "pa_dBm", "doa_deg"]
    missing = [field for field in required if mapping[field] is None]
    if missing:
        raise HTTPException(400, f"missing PDW columns: {', '.join(missing)}")

    pulse_index = _num(df[mapping["pulse_index"]]) if mapping["pulse_index"] else pd.Series(dtype="float64")
    if pulse_index.empty:
        pulse_index = pd.Series(range(1, len(df) + 1), index=df.index)
    else:
        pulse_index = pulse_index.where(pulse_index.notna(), pd.Series(range(1, len(df) + 1), index=df.index))

    standardized = pd.DataFrame({
        "pulse_index": pulse_index.astype("int64"),
        "toa_us": _maybe_toa_to_us(df[mapping["toa_us"]], mapping["toa_us"]),
        "rf_MHz": _maybe_hz_to_mhz(df[mapping["rf_MHz"]]),
        "pw_us": _maybe_pulse_width_to_us(df[mapping["pw_us"]], mapping["pw_us"]),
        "pa_dBm": _num(df[mapping["pa_dBm"]]),
        "doa_deg": _num(df[mapping["doa_deg"]]),
    })
    if include_cluster:
        if mapping["emitter_cluster_id"]:
            labels = df[mapping["emitter_cluster_id"]].astype(str)
            standardized["emitter_cluster_id"] = labels.map(lambda value: value if value.startswith("EC_") else f"EC_{value}")
        else:
            standardized["emitter_cluster_id"] = "EC_000"
        standardized["confidence"] = _num(df[mapping["confidence"]]).fillna(0.8) if mapping["confidence"] else 0.8
        if mapping["truth_label"]:
            truth = _num(df[mapping["truth_label"]])
            standardized["RadarID"] = truth
            standardized["true_label"] = truth

    standardized = standardized.dropna(subset=["toa_us", "rf_MHz", "pw_us", "pa_dBm", "doa_deg"]).copy()
    standardized.to_csv(target, index=False, encoding="utf-8-sig")
    return target


def _cluster_number(value: Any) -> int:
    text = str(value or "0")
    try:
        return int(float(text))
    except ValueError:
        pass
    digits = "".join(ch for ch in text if ch.isdigit())
    return int(digits) if digits else 0


def _densest_toa_window(csv_path: Path, window_us: float) -> tuple[float | None, float | None, int]:
    toas: list[float] = []
    with csv_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        for row in reader:
            try:
                toa = float(row.get("toa_us", 0) or 0)
            except ValueError:
                continue
            toas.append(toa)

    if not toas:
        return None, None, 0

    toas.sort()
    best_start = toas[0]
    best_count = 0
    right = 0
    for left, start in enumerate(toas):
        if right < left:
            right = left
        while right < len(toas) and toas[right] <= start + window_us:
            right += 1
        count = right - left
        if count > best_count:
            best_count = count
            best_start = start
    return best_start, best_start + window_us, best_count


def _legacy_sort_rows(
    csv_path: Path,
    limit: int | None = None,
    window_start_us: float | None = None,
    window_end_us: float | None = None,
) -> list[dict[str, Any]]:

    rows: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        for index, row in enumerate(reader):
            if limit is not None and index >= limit:
                break
            toa_us = float(row.get("toa_us", 0) or 0)
            if window_start_us is not None and toa_us < window_start_us:
                continue
            if window_end_us is not None and toa_us > window_end_us:
                continue
            rows.append(
                {
                    "pulse_index": int(float(row.get("pulse_index", index) or index)),
                    "TOA": toa_us,
                    "RF": float(row.get("rf_MHz", 0) or 0),
                    "PW": float(row.get("pw_us", 0) or 0),
                    "PA": float(row.get("pa_dBm", 0) or 0),
                    "DOA": float(row.get("doa_deg", 0) or 0),
                    "ID": _cluster_number(row.get("emitter_cluster_id")),
                    "emitter_cluster_id": row.get("emitter_cluster_id"),
                    "confidence": float(row.get("confidence", 0) or 0),
                }
            )
    return rows


def _legacy_sort_sample_rows(csv_path: Path, max_rows: int = 15000) -> list[dict[str, Any]]:
    total_rows = _count_csv_rows(csv_path)
    if total_rows <= max_rows:
        return _legacy_sort_rows(csv_path)
    step = max(total_rows / max_rows, 1.0)
    rows: list[dict[str, Any]] = []
    next_pick = 0.0
    with csv_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        for index, row in enumerate(reader):
            if index + 1e-9 < next_pick:
                continue
            next_pick += step
            toa_us = float(row.get("toa_us", 0) or 0)
            rows.append(
                {
                    "pulse_index": int(float(row.get("pulse_index", index) or index)),
                    "TOA": toa_us,
                    "RF": float(row.get("rf_MHz", 0) or 0),
                    "PW": float(row.get("pw_us", 0) or 0),
                    "PA": float(row.get("pa_dBm", 0) or 0),
                    "DOA": float(row.get("doa_deg", 0) or 0),
                    "ID": _cluster_number(row.get("emitter_cluster_id")),
                    "emitter_cluster_id": row.get("emitter_cluster_id"),
                    "confidence": float(row.get("confidence", 0) or 0),
                }
            )
            if len(rows) >= max_rows:
                break
    return rows


def _legacy_sort_cluster_summaries(csv_path: Path) -> list[dict[str, Any]]:
    summaries: dict[int, dict[str, Any]] = {}
    with csv_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        for row in reader:
            cluster_id = _cluster_number(row.get("emitter_cluster_id"))
            item = summaries.setdefault(
                cluster_id,
                {
                    "ID": cluster_id,
                    "count": 0,
                    "rf_sum": 0.0,
                    "pw_sum": 0.0,
                    "doa_sum": 0.0,
                },
            )
            item["count"] += 1
            item["rf_sum"] += float(row.get("rf_MHz", 0) or 0)
            item["pw_sum"] += float(row.get("pw_us", 0) or 0)
            item["doa_sum"] += float(row.get("doa_deg", 0) or 0)
    result = []
    for item in summaries.values():
        count = max(int(item["count"]), 1)
        result.append(
            {
                "ID": item["ID"],
                "count": int(item["count"]),
                "RF": item["rf_sum"] / count,
                "PW": item["pw_sum"] / count,
                "DOA": item["doa_sum"] / count,
            }
        )
    return sorted(result, key=lambda value: value["ID"])


def _legacy_recognition_rows(csv_path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        for index, row in enumerate(reader, start=1):
            rows.append(
                {
                    "RadarID": row.get("matched_target_id") or row.get("emitter_cluster_id") or f"RADAR_{index}",
                    "ID": index,
                    "trueLabel": row.get("emitter_cluster_id") or "--",
                    "predLabel": index,
                    "型号": row.get("radar_type") or row.get("emitter_type") or "未知型号",
                    "confidence": float(row.get("confidence", 0) or 0),
                    "DOA": row.get("doa_range_deg") or "",
                    "RF": row.get("frequency_range_MHz") or "",
                    "PW": row.get("pw_range_us") or "",
                    "work_mode": row.get("work_mode") or "",
                    "pri_feature": row.get("pri_feature") or "",
                    "pulseCount": int(float(row.get("pulse_count", 0) or 0)),
                }
            )
    return rows


def _metrics_from_file(path: Path) -> dict[str, Any]:
    candidates = [
        path.parent / "metrics.json",
        path.parent.parent / "metrics.json",
        *sorted(path.parent.glob("*_metrics.json")),
    ]
    for metrics_path in candidates:
        if not metrics_path.exists():
            continue
        try:
            return json.loads(metrics_path.read_text(encoding="utf-8"))
        except Exception:
            continue
    for summary_path in path.parent.glob("*summary.json"):
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(summary, dict):
            return summary
    return {}


@router.post("/upload", response_model=LegacyUploadResponse)
def legacy_upload(file: UploadFile = File(...), user: User = Depends(get_current_user)):
    if not file.filename:
        raise HTTPException(400, "no file uploaded")
    raw_target = _legacy_root(user) / "raw_input.csv"
    target = _legacy_root(user) / "input.csv"
    with raw_target.open("wb") as output:
        shutil.copyfileobj(file.file, output)
    _standardize_legacy_csv(raw_target, target)
    return {"success": True, "path": str(target), "pulseCount": _count_csv_rows(target)}


@router.post("/clean", response_model=LegacyCleanResponse)
def legacy_clean(
    file: UploadFile = File(...),
    structureGapThreshold: float | None = Form(None),
    threshold: float | None = Form(None),
    user: User = Depends(get_current_user),
):
    raw_target = _legacy_root(user) / "raw_clean_input.csv"
    target = _legacy_root(user) / "clean_input.csv"
    with raw_target.open("wb") as output:
        shutil.copyfileobj(file.file, output)
    _standardize_legacy_csv(raw_target, target)
    params = {}
    if structureGapThreshold is not None:
        params["structureGapThreshold"] = structureGapThreshold
    if threshold is not None:
        params["threshold"] = threshold
    result = _run_lab_algorithm("clean", target, params, user)
    output_file = Path(result.get("output_file"))
    noise_file = Path(result.get("noise_file", output_file.parent / "noise.csv"))
    metrics = _metrics_from_file(output_file)
    return {
        "success": True,
        "clean_data": _csv_preview(output_file).get("rows", []),
        "noise_data": _csv_preview(noise_file).get("rows", []),
        "metrics": metrics,
    }


@router.post("/sort", response_model=LegacySortResponse)
def legacy_sort(data: LegacySortRequest, user: User = Depends(get_current_user)):
    legacy_algorithm = (data.algorithm or "").strip().lower()
    if legacy_algorithm in {"xidian", "xidian_sorting", "real_time_signal_sorting", "chengdian2", "cd2", "uestc2", "chengdian2_sorting", "chengdian1", "cd1", "uestc1", "chengdian1_sorting", "zhongshan", "sysu", "zhongshan_sorting", "sysu_sorting"}:
        input_path = _legacy_root(user) / "raw_input.csv"
    else:
        input_path = _legacy_root(user) / "input.csv"
    if not input_path.exists():
        raise HTTPException(400, "please upload data file first")
    result = _run_lab_algorithm("sorting", input_path, data.params or {}, user, legacy_algorithm=data.algorithm)
    output_file = Path(result.get("output_file"))
    preview_window_us = settings.DEFAULT_CHART_WINDOW_US
    total_rows = _count_csv_rows(output_file)
    window_start_us, window_end_us, window_count = _densest_toa_window(output_file, preview_window_us)
    rows = _legacy_sort_rows(output_file, window_start_us=window_start_us, window_end_us=window_end_us)
    clusters = _legacy_sort_cluster_summaries(output_file)
    cluster_ids = sorted({row["ID"] for row in clusters if row["ID"] > 0})
    metrics = _metrics_from_file(output_file)
    metrics.setdefault("cluster_count", result.get("clusters_found") or len(cluster_ids))
    metrics.setdefault("utilization", sum(row["count"] for row in clusters if row["ID"] > 0) / total_rows if total_rows else 0)
    metrics.setdefault("total_rows", total_rows)
    metrics.setdefault("preview_rows", len(rows))
    metrics.setdefault("preview_window_seconds", preview_window_us / 1_000_000.0)
    metrics.setdefault("preview_window_mode", "densest")
    metrics.setdefault("preview_window_start_us", window_start_us)
    metrics.setdefault("preview_window_end_us", window_end_us)
    metrics.setdefault("preview_window_source_rows", window_count)
    return {
        "success": True,
        "data": rows,
        "clusters": clusters,
        "metrics": metrics,
        "labelMap": {},
        "preview": total_rows > len(rows),
        "totalRows": total_rows,
        "previewRows": len(rows),
        "algorithm_id": result.get("algorithm_id"),
        "run_id": result.get("run_id"),
        "params": result.get("params", {}),
    }


@router.post("/recognize", response_model=LegacyRecognizeResponse)
def legacy_recognize(
    file: UploadFile = File(...),
    weight: UploadFile | None = File(None),
    user: User = Depends(get_current_user),
):
    return _legacy_recognize_with_algorithm(file=file, weight=weight, user=user, legacy_algorithm=None)


def _legacy_recognize_with_algorithm(
    file: UploadFile,
    user: User,
    legacy_algorithm: str | None = None,
    weight: UploadFile | None = None,
):
    raw_target = _legacy_root(user) / "raw_recognition_input.csv"
    target = _legacy_root(user) / "recognition_input.csv"
    with raw_target.open("wb") as output:
        shutil.copyfileobj(file.file, output)
    _standardize_legacy_csv(raw_target, target, include_cluster=True)
    params = {"weight_file_name": weight.filename} if weight and weight.filename else {}
    result = _run_lab_algorithm("recognition", target, params, user, legacy_algorithm=legacy_algorithm)
    output_file = Path(result.get("output_file"))
    rows = _legacy_recognition_rows(output_file)
    metrics = _metrics_from_file(output_file)
    from app.services.sorting_metrics import (
        _missing_recognition_metrics,
        compute_unified_recognition_metrics,
        merge_unified_recognition_metrics,
    )
    try:
        unified = compute_unified_recognition_metrics(target, output_file)
    except Exception:
        unified = _missing_recognition_metrics("compute_error")
    metrics = merge_unified_recognition_metrics(metrics, unified)
    metrics.setdefault("sample_count", len(rows))
    metrics.setdefault("segment_count", len(rows))
    metrics["accuracy"] = unified.get("recognition_accuracy")
    metrics["recognition_accuracy"] = unified.get("recognition_accuracy")
    metrics["recognition_rate"] = unified.get("recognition_rate")
    metrics["correct_pulses"] = unified.get("correct_pulses")
    metrics["total_pulses"] = unified.get("total_pulses")
    confidences = [float(row.get("confidence") or 0) for row in rows if row.get("confidence") not in {None, ""}]
    if confidences:
        metrics.setdefault("mean_confidence", sum(confidences) / len(confidences))
    return {"success": True, "data": rows, "metrics": metrics}


@router.post("/recognize-chengdian1", response_model=LegacyRecognizeResponse)
def legacy_recognize_chengdian1(file: UploadFile = File(...), user: User = Depends(get_current_user)):
    return _legacy_recognize_with_algorithm(file=file, user=user, legacy_algorithm="chengdian1")


@router.post("/recognize-xidian", response_model=LegacyRecognizeResponse)
def legacy_recognize_xidian(file: UploadFile = File(...), user: User = Depends(get_current_user)):
    return _legacy_recognize_with_algorithm(file=file, user=user, legacy_algorithm="xidian")


@router.post("/recognize-chengdian2", response_model=LegacyRecognizeResponse)
def legacy_recognize_chengdian2(file: UploadFile = File(...), user: User = Depends(get_current_user)):
    return _legacy_recognize_with_algorithm(file=file, user=user, legacy_algorithm="chengdian2")


@router.post("/recognize-zhongshan", response_model=LegacyRecognizeResponse)
def legacy_recognize_zhongshan(file: UploadFile = File(...), user: User = Depends(get_current_user)):
    return _legacy_recognize_with_algorithm(file=file, user=user, legacy_algorithm="zhongshan")
