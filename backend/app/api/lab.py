"""Algorithm parameter lab APIs.

These endpoints are for parameter tuning and visualization only. They do not
write sorting/recognition/emitter results into the formal task result tables.
"""

from __future__ import annotations

import csv
import json
import re
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.core.auth import get_current_user
from app.core.config import settings
from app.core.database import SessionLocal, get_db
from app.models.user import User
from app.services.storage_policy import StoragePolicy, execute_cleanup, plan_cleanup
from app.services.algorithm_scheduler import mark_algorithm_active, mark_algorithm_inactive
from app.utils.id_gen import gen_id
from app.utils.storage import copy_upload_limited, safe_child_path, safe_upload_name
from app.schemas.lab import LabRunResponse

router = APIRouter(
    prefix="/api/lab",
    tags=["算法验证"],
    # 不再用 router 级 require_admin：让学校账号也能在验证实验室跑自己的算法。
    # 普通用户只能跑 algorithms_for_user(user) 内的算法，admin 不限。
    # 端点内通过 can_manage_algorithm 做学校归属校验。
)

SUPPORTED_EXTENSIONS = {".csv", ".xlsx", ".xls"}
MODEL_EXTENSIONS = {".pt", ".pth", ".joblib", ".pkl", ".onnx", ".h5", ".keras", ".bin"}


def _is_lab_run_id(value: str) -> bool:
    text = str(value or "")
    return (
        len(text) == 12
        and text.startswith("LAB_")
        and all(char in "ABCDEF0123456789" for char in text[4:])
    )


def _normalize_input_columns(input_path: Path) -> None:
    """对上传的 CSV 做字段名归一化（toa/TOA/到达时间 → toa_s 等）。

    与主流程 data.py 的 _standardize_dataframe 不同，这里只改列名不做单位换算，
    因为各算法对输入单位的预期可能不同。仅确保标准列名存在，让算法能找到字段。
    失败时静默跳过（不阻塞非 CSV 输入或已标准化的文件）。
    """
    if input_path.suffix.lower() not in {".csv"}:
        return
    try:
        # 复用 data.py 的字段别名映射
        from app.api.data import FIELD_ALIASES, _normalized_header
        import pandas as pd

        df = pd.read_csv(input_path, encoding="utf-8-sig", nrows=0)
        if df.empty and not df.columns.size:
            return
        rename_map: dict[str, str] = {}
        for col in df.columns:
            source = str(col).strip()
            normalized = _normalized_header(source)
            target = FIELD_ALIASES.get(normalized)
            if target and target != source:
                rename_map[source] = target
        if not rename_map:
            return  # 列名已标准或无已知别名
        df = pd.read_csv(input_path, encoding="utf-8-sig")
        df.rename(columns=rename_map, inplace=True)
        df.to_csv(input_path, index=False, encoding="utf-8-sig")
    except Exception:
        # 归一化失败不阻塞——让算法自己报具体错误（更友好）
        return


class LabRunCancelled(RuntimeError):
    """Raised when a lab run is cancelled by the user."""


def _project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _algorithms_dir() -> Path:
    configured = Path(settings.ALGORITHM_ROOT).resolve()
    source_default = Path(__file__).resolve().parents[3] / "algorithms"
    return _project_root() / "algorithms" if configured == source_default.resolve() else configured


def _lab_root() -> Path:
    root = Path(settings.STORAGE_ROOT) / "lab_runs"
    root.mkdir(parents=True, exist_ok=True)
    return root


# 保留的最近 lab run 数量（超出按时间倒序删除最旧的）
LAB_RUNS_KEEP_COUNT = 20


def _cleanup_old_lab_runs(keep: int = LAB_RUNS_KEEP_COUNT) -> int:
    """Compatibility wrapper around the common, dry-run-first retention policy."""
    policy = StoragePolicy(
        lab_run_retention_days=settings.LAB_RUN_RETENTION_DAYS,
        lab_run_keep_per_user=min(keep, settings.LAB_RUN_KEEP_PER_USER),
        lab_run_max_total_bytes=settings.LAB_RUN_MAX_TOTAL_BYTES,
        sorted_result_retention_days=settings.SORTED_RESULT_RETENTION_DAYS,
        validation_retention_days=settings.VALIDATION_RETENTION_DAYS,
    )
    plan = plan_cleanup(Path(settings.STORAGE_ROOT), policy)
    result = execute_cleanup(plan, dry_run=settings.STORAGE_CLEANUP_DRY_RUN_DEFAULT)
    return result.targets_deleted


def _sorted_results_dir() -> Path:
    """分选结果归档目录（运行时 STORAGE_ROOT/sorted_results/）。

    分选成功后，把带伪标签（emitter_cluster_id）的标准 PDW CSV 归档到这里，
    方便作为识别算法的输入数据。
    """
    root = Path(settings.STORAGE_ROOT) / "sorted_results"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _archive_sorting_result(run_dir: Path, algorithm_id: str, run_result: dict[str, Any]) -> str | None:
    """把分选结果归档到 sorted_results/，返回归档文件路径（失败返回 None）。

    文件名格式：{algorithm_id}_{时间戳}.csv
    只归档 algorithm_type=sorting 的输出（带 emitter_cluster_id 的标准 PDW 文件）。
    """
    import shutil
    output_file_str = run_result.get("output_file") if isinstance(run_result, dict) else None
    if not output_file_str:
        return None
    output_file = Path(output_file_str)
    if not output_file.exists():
        return None
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    # 清理 algorithm_id 中的不安全字符
    safe_algo = re.sub(r"[^A-Za-z0-9_-]", "_", algorithm_id)
    archive_path = _sorted_results_dir() / f"{safe_algo}_{timestamp}.csv"
    try:
        shutil.copy2(output_file, archive_path)
        return str(archive_path)
    except Exception:
        return None


def _lab_run_dir(run_id: str) -> Path:
    if not _is_lab_run_id(run_id):
        raise HTTPException(400, "invalid lab run id")
    try:
        return safe_child_path(_lab_root(), run_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _load_manifest(algorithm_id: str) -> tuple[Path, dict[str, Any]]:
    for manifest_path in _algorithms_dir().glob("*/manifest.json"):
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if manifest.get("algorithm_id") == algorithm_id:
            return manifest_path.parent, manifest
    raise HTTPException(404, "algorithm not found")


def _registry_params(algorithm_id: str) -> dict[str, Any]:
    registry_path = _algorithms_dir() / "algorithm_registry.json"
    if not registry_path.exists():
        return {}
    try:
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    params = registry.get("params", {}).get(algorithm_id, {})
    return params if isinstance(params, dict) else {}


def _parse_params(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except Exception as exc:
        raise HTTPException(400, "params must be a JSON object") from exc
    if not isinstance(parsed, dict):
        raise HTTPException(400, "params must be a JSON object")
    return parsed


def _submitted_params(raw: str | None, manifest: dict[str, Any]) -> dict[str, Any]:
    """Parse and validate the *caller supplied* params block before defaults.

    The lab UI always submits a concrete params object.  Direct interface calls
    must do the same; otherwise an empty object could silently fall back to
    manifest defaults and bypass front-end required-field checks.
    """
    submitted = _parse_params(raw)
    manifest_params = manifest.get("params") or {}
    if manifest_params and not submitted:
        raise HTTPException(400, "params 不能为空")
    metadata = manifest.get("param_metadata") or {}
    missing = [
        name
        for name in manifest_params
        if (metadata.get(name) or {}).get("editable", True) is not False and name not in submitted
    ]
    if missing:
        raise HTTPException(400, f"params 缺少必填参数: {', '.join(missing)}")
    return submitted


def _csv_preview(path: Path, limit: int = 5000) -> dict[str, Any]:
    if not path.exists():
        return {"fields": [], "rows": []}
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        fields = reader.fieldnames or []
        for index, row in enumerate(reader):
            if index >= limit:
                break
            rows.append(row)
    return {"fields": fields, "rows": rows}


def _count_csv_rows(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.reader(source)
        try:
            next(reader)
        except StopIteration:
            return 0
        return sum(1 for _ in reader)


def _cluster_number(value: Any) -> int:
    text = str(value or "0")
    try:
        return int(float(text))
    except ValueError:
        pass
    digits = "".join(ch for ch in text if ch.isdigit())
    return int(digits or 0)


def _normalize_cluster_label(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    lowered = text.lower()
    if lowered in {"noise", "nan", "none", "null"}:
        return "EC_000"
    try:
        numeric = int(float(text))
        return "EC_000" if numeric <= 0 else f"EC_{numeric:03d}"
    except ValueError:
        pass
    digits = "".join(ch for ch in text if ch.isdigit())
    if digits:
        numeric = int(digits)
        return "EC_000" if numeric <= 0 else f"EC_{numeric:03d}"
    return text


def _is_noise_cluster(value: Any) -> bool:
    label = _normalize_cluster_label(value)
    return label == "EC_000" or label.strip().lower() in {"", "0", "noise"}


def _validate_lab_input_file(manifest: dict[str, Any], input_path: Path) -> None:
    """Validate lab input requirements declared by the algorithm manifest."""
    if manifest.get("input_format") != "sorting_result_csv":
        return
    if input_path.suffix.lower() != ".csv":
        raise HTTPException(400, "识别算法需要上传分选结果 CSV")
    with input_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        fields = set(reader.fieldnames or [])
        if "emitter_cluster_id" not in fields:
            raise HTTPException(400, "识别算法输入缺少簇ID列 emitter_cluster_id")
        has_valid_cluster = any(
            not _is_noise_cluster(row.get("emitter_cluster_id"))
            for row in reader
        )
    if not has_valid_cluster:
        raise HTTPException(400, "识别算法输入缺少有效簇ID")


def _parse_toa_us(row: dict[str, Any], fields: set[str]) -> float | None:
    """从 CSV 行提取 TOA 并统一换算为微秒。

    算法输出 CSV 的 TOA 列可能是 toa_s（秒）或 toa_us（微秒）。
    统一换算到微秒，供稠密时间窗口计算使用。
    返回 None 表示该行没有有效 TOA。
    """
    try:
        if "toa_us" in fields:
            return float(row.get("toa_us", 0) or 0)
        if "toa_s" in fields:
            return float(row.get("toa_s", 0) or 0) * 1_000_000.0
    except (TypeError, ValueError):
        return None
    return None


def _csv_densest_time_window(path: Path, window_us: float = settings.DEFAULT_CHART_WINDOW_US) -> dict[str, Any]:
    if not path.exists():
        return {"fields": [], "rows": []}
    toas: list[float] = []
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        fields = reader.fieldnames or []
        field_set = set(fields)
        if "toa_s" not in field_set and "toa_us" not in field_set:
            return _csv_preview(path)
        for row in reader:
            toa = _parse_toa_us(row, field_set)
            if toa is not None:
                toas.append(toa)
    if not toas:
        return {"fields": fields, "rows": []}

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
    window_end = best_start + window_us
    # 返回窗口边界（微秒），供前端统一两个散点图的时间轴
    toa_window = [best_start / 1000.0, window_end / 1000.0]  # ms
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        fields = reader.fieldnames or []
        field_set = set(fields)
        for row in reader:
            toa = _parse_toa_us(row, field_set)
            if toa is not None and best_start <= toa <= window_end:
                rows.append(row)
    return {"fields": fields, "rows": rows, "toa_window": toa_window}


def _scatter_sample(path: Path, max_points: int = 1000) -> dict[str, Any]:
    """从输出 CSV 全量数据均匀采样散点，供前端分选后散点图使用。

    返回 {"points": [[toa_ms, rf_GHz], …], "cluster_ids": ["EC_001", …]}
    cluster_ids 与 points 一一对应，前端可按簇着色。
    """
    if not path.exists():
        return {"points": [], "cluster_ids": []}
    total = _count_csv_rows(path)
    if total == 0:
        return {"points": [], "cluster_ids": []}
    step = max(1, total // max_points)
    points: list[list[float]] = []
    cluster_ids: list[str] = []
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        fields = set(reader.fieldnames or [])
        has_cluster = "emitter_cluster_id" in fields
        for index, row in enumerate(reader):
            if len(points) >= max_points:
                break
            if index % step != 0:
                continue
            try:
                toa = _parse_toa_us(row, fields)
                rf_raw = float(row.get("rf_MHz", 0) or 0)
                if toa is not None and toa > 0:
                    points.append([toa / 1000.0, rf_raw / 1000.0])
                    cluster_ids.append(str(row.get("emitter_cluster_id", "")) if has_cluster else "")
            except (TypeError, ValueError):
                continue
    return {"points": points, "cluster_ids": cluster_ids}


def _sorting_cluster_summaries(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    summaries: dict[str, dict[str, Any]] = {}
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        fields = set(reader.fieldnames or [])
        if "emitter_cluster_id" not in fields:
            return []
        for row in reader:
            raw_cluster = row.get("emitter_cluster_id")
            if _is_noise_cluster(raw_cluster):
                continue
            cluster_id = _normalize_cluster_label(raw_cluster)
            item = summaries.setdefault(
                cluster_id,
                {"ID": cluster_id, "count": 0, "rf_sum": 0.0, "pw_sum": 0.0, "doa_sum": 0.0},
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
    return sorted(result, key=lambda value: _cluster_number(value["ID"]))


def _write_run_meta(run_dir: Path, meta: dict[str, Any]) -> None:
    meta_path = run_dir / "run.json"
    temp_path = run_dir / "run.json.tmp"
    temp_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    temp_path.replace(meta_path)


def _read_run_meta(run_dir: Path) -> dict[str, Any]:
    meta_path = run_dir / "run.json"
    if not meta_path.exists():
        return {}
    for _ in range(3):
        try:
            content = meta_path.read_text(encoding="utf-8")
            if content.strip():
                return json.loads(content)
        except Exception:
            pass
        time.sleep(0.05)
    return {}


def _merge_run_meta(run_dir: Path, updates: dict[str, Any]) -> dict[str, Any]:
    meta = _read_run_meta(run_dir)
    meta.update(updates)
    _write_run_meta(run_dir, meta)
    return meta


def _cancel_file(run_dir: Path) -> Path:
    return run_dir / "cancel.requested"


def _pid_file(run_dir: Path) -> Path:
    return run_dir / "process.pid"


# _process_is_alive 由 app.utils.platform_process 提供（跨平台实现）


def _infer_outputs_from_run_dir(run_dir: Path) -> dict[str, Any]:
    outputs: dict[str, Any] = {}
    for name in ("result.csv", "recognition_result.csv", "sorting_result.csv"):
        path = run_dir / name
        if path.exists() and path.stat().st_size > 0:
            outputs["output_file"] = str(path)
            break
    optional_files = {
        "noise_file": "noise.csv",
        "presence_output_file": "presence_result.csv",
        "row_output_file": "chengdian2_row_recognition.csv",
        "group_output_file": "chengdian2_group_recognition.csv",
        "metrics_file": "metrics.json",
    }
    for key, name in optional_files.items():
        path = run_dir / name
        if path.exists() and path.stat().st_size > 0:
            outputs[key] = str(path)
    metrics_path = run_dir / "metrics.json"
    if metrics_path.exists():
        try:
            metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
            if "emitters_recognized" in metrics:
                outputs["emitters_recognized"] = metrics["emitters_recognized"]
            if "clusters_found" in metrics:
                outputs["clusters_found"] = metrics["clusters_found"]
            for key in ("accuracy", "recognition_accuracy", "recognition_rate", "correct_emitters", "total_emitters"):
                if key in metrics:
                    outputs[key] = metrics[key]
        except Exception:
            pass
    return outputs


def _repair_stale_lab_run(run_dir: Path, meta: dict[str, Any]) -> dict[str, Any]:
    status = str(meta.get("status") or "").lower()
    if status not in {"queued", "running"}:
        return meta

    pid_path = _pid_file(run_dir)
    if pid_path.exists():
        try:
            pid = int(pid_path.read_text(encoding="utf-8").strip())
        except Exception:
            pid = 0
        if pid and _process_is_alive(pid):
            return meta

    inferred_outputs = _infer_outputs_from_run_dir(run_dir)
    if inferred_outputs.get("output_file"):
        # Basic CSV integrity check: verify the output file is readable and has at least a header row
        output_path = Path(inferred_outputs["output_file"])
        try:
            with output_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
                reader = csv.reader(f)
                try:
                    header = next(reader)
                except StopIteration:
                    raise ValueError("empty CSV")
                if not header or all(cell.strip() == "" for cell in header):
                    raise ValueError("CSV has no valid header")
        except Exception:
            # CSV is corrupt, empty, or unreadable — leave status as-is (stale/failed)
            return meta

        meta = _merge_run_meta(
            run_dir,
            {
                "status": "success",
                "error": None,
                "finished_at": meta.get("finished_at") or datetime.now(timezone.utc).isoformat(),
                "outputs": {**(meta.get("outputs") or {}), **inferred_outputs},
            },
        )
        try:
            pid_path.unlink(missing_ok=True)
        except Exception:
            pass
    return meta


# 跨平台进程组终止（Windows: taskkill /T；Linux: killpg）
from app.utils.platform_process import (
    algorithm_subprocess_env,
    create_subprocess_group_kwargs,
    terminate_subprocess_group as _terminate_process_group,
    is_process_alive as _process_is_alive,
)
from app.utils.safe_subprocess import popen_checked


def _build_run_response(run_dir: Path, meta: dict[str, Any]) -> dict[str, Any]:
    outputs = meta.get("outputs") if isinstance(meta.get("outputs"), dict) else {}
    status = str(meta.get("status") or "").lower()

    # 运行中的轮询只返回元数据，不做重型 CSV 解析（避免每次轮询都读 500k 行文件）
    if status in ("queued", "running"):
        progress = {}
        progress_path = run_dir / "progress.json"
        if progress_path.exists():
            try:
                progress = json.loads(progress_path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {**meta, "metrics": {}, "result": {"fields": [], "rows": []},
                "noise": {"fields": [], "rows": []}, "clusters": [],
                "totalRows": 0, "previewRows": 0, "preview": False, "outputs": outputs,
                "progress": progress,
                "remote": outputs if meta.get("runtime") == "remote_agent" else None}

    output_file = Path(outputs.get("output_file", run_dir / "result.csv"))
    noise_file = Path(outputs.get("noise_file", run_dir / "noise.csv"))
    metrics_path = run_dir / "metrics.json"
    metrics = {}
    if metrics_path.exists():
        try:
            metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
        except Exception:
            metrics = {}
    total_rows = _count_csv_rows(output_file)
    clusters = _sorting_cluster_summaries(output_file)
    result = _csv_densest_time_window(output_file) if clusters else _csv_preview(output_file)

    if meta.get("algorithm_type") == "sorting" and output_file.exists():
        from app.services.sorting_metrics import (
            build_missing_sorting_metrics,
            compute_unified_sorting_metrics,
            merge_unified_metrics,
        )
        input_path_str = meta.get("input_file") or (outputs.get("input_file") if isinstance(outputs, dict) else None)
        if input_path_str and Path(input_path_str).exists():
            try:
                unified = compute_unified_sorting_metrics(input_path_str, output_file)
                metrics = merge_unified_metrics(metrics, unified)
            except Exception:
                unified = build_missing_sorting_metrics("compute_error")
                metrics = merge_unified_metrics(metrics, unified)
        else:
            unified = build_missing_sorting_metrics("input_missing")
            metrics = merge_unified_metrics(metrics, unified)

    # 识别算法统一准确率：从分选结果推导真值型号，对比识别结果
    if meta.get("algorithm_type") == "recognition" and output_file.exists():
        from app.services.sorting_metrics import (
            _missing_recognition_metrics,
            compute_unified_recognition_metrics,
            merge_unified_recognition_metrics,
        )
        # 优先使用算法返回的 native_output_file（成电1会产出带 SortLabel/RadarID 的中间标签文件），
        # 找不到再退回识别输入文件；避免把原始 PDW 文件当作分选结果导致无法计算识别准确率。
        truth_candidates = []
        native_output = outputs.get("native_output_file") if isinstance(outputs, dict) else None
        if native_output and Path(str(native_output)).exists():
            truth_candidates.append(Path(str(native_output)))
        sorting_input = meta.get("input_file")
        if sorting_input and Path(sorting_input).exists():
            truth_candidates.append(Path(sorting_input))

        unified_rec = None
        for truth_source in truth_candidates:
            try:
                candidate_metrics = compute_unified_recognition_metrics(truth_source, output_file)
                if candidate_metrics.get("has_truth"):
                    unified_rec = candidate_metrics
                    break
                if unified_rec is None:
                    unified_rec = candidate_metrics
            except Exception:
                pass
        if unified_rec is None:
            unified_rec = _missing_recognition_metrics(
                "sorting_input_missing" if not truth_candidates else "compute_error"
            )
        metrics = merge_unified_recognition_metrics(metrics, unified_rec)

        # 从识别输出 CSV 提取识别数和平均置信度
        try:
            with output_file.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
                reader = csv.DictReader(f)
                rows = list(reader)
                if rows:
                    mapped_rows = [
                        row for row in rows
                        if row.get("mapping_status") in {"mapped_by_id", "mapped_by_name"}
                    ]
                    recognized_rows = mapped_rows if "mapping_status" in (reader.fieldnames or []) else rows
                    model_keys = {
                        str(row.get("predicted_radar_id") or "").strip()
                        or str(row.get("canonical_name") or row.get("display_name") or row.get("radar_type") or "").strip()
                        for row in recognized_rows
                    }
                    detected_count = len(model_keys - {""})
                    metrics["emitters_recognized"] = detected_count
                    metrics["detected_source_count"] = detected_count
                    confidences = []
                    for row in rows:
                        try:
                            c = float(row.get("confidence", 0) or 0)
                            if c > 0:
                                confidences.append(c)
                        except (TypeError, ValueError):
                            pass
                    if confidences:
                        metrics["mean_confidence"] = sum(confidences) / len(confidences)
        except Exception:
            pass
        try:
            metrics_path.write_text(
                json.dumps(metrics, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8",
            )
        except Exception:
            pass

    progress = {}
    progress_path = run_dir / "progress.json"
    if progress_path.exists():
        try:
            progress = json.loads(progress_path.read_text(encoding="utf-8"))
        except Exception:
            pass

    return {
        **meta, "metrics": metrics, "result": result,
        "noise": _csv_preview(noise_file), "clusters": clusters,
        "totalRows": total_rows, "previewRows": len(result.get("rows", [])),
        "preview": total_rows > len(result.get("rows", [])),
        "outputs": outputs, "scatter": _scatter_sample(output_file),
        "toa_window": result.get("toa_window"),
        "progress": progress,
        "remote": outputs if meta.get("runtime") == "remote_agent" else None,
    }


def _run_remote_agent(manifest: dict[str, Any], run_dir: Path, input_path: Path, params: dict[str, Any]) -> dict[str, Any]:
    remote = manifest.get("remote") or {}
    agent_url = str(remote.get("agent_url") or "").rstrip("/")
    if not agent_url:
        raise HTTPException(400, "remote algorithm missing remote.agent_url")

    payload = {
        "algorithm_id": manifest["algorithm_id"],
        "remote_entry": remote.get("entry") or manifest.get("entry") or manifest["algorithm_id"],
        "params": params,
        "input_file": str(input_path),
        "run_dir": str(run_dir),
        "expected_outputs": ["result.csv", "metrics.json", "preview.json", "log.txt"],
    }
    request = urllib.request.Request(
        f"{agent_url}/agent/run",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            body = response.read().decode("utf-8", errors="replace")
            return json.loads(body or "{}")
    except urllib.error.URLError as exc:
        raise HTTPException(502, f"remote agent unavailable: {exc}") from exc


def _run_python_plugin(plugin_dir: Path, manifest: dict[str, Any], run_dir: Path, input_path: Path, params: dict[str, Any]) -> dict[str, Any]:
    entry = plugin_dir / manifest.get("entry", "main.py")
    if not entry.exists():
        raise HTTPException(404, "algorithm entry file not found")
    config = {
        "task_id": None,
        "run_id": run_dir.name,
        "lab_run": True,
        "input_file": str(input_path),
        "output_dir": str(run_dir),
        "params": params,
        "algorithm": manifest,
    }
    config_json = json.dumps(config, ensure_ascii=False)
    result_path = run_dir / "result.json"
    script = (
        "import importlib.util, json, pathlib, sys\n"
        f"entry = pathlib.Path({str(entry)!r})\n"
        f"config = json.loads({config_json!r})\n"
        "spec = importlib.util.spec_from_file_location('lab_algorithm', entry)\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "sys.path.insert(0, str(entry.parent))\n"
        "spec.loader.exec_module(module)\n"
        "result = module.run(config)\n"
        f"pathlib.Path({str(result_path)!r}).write_text(json.dumps(result or {{}}, ensure_ascii=False), encoding='utf-8')\n"
    )
    if _cancel_file(run_dir).exists():
        raise LabRunCancelled("算法运行已取消")

    log_path = run_dir / "log.txt"
    log_handle = log_path.open("w", encoding="utf-8")
    process = popen_checked(
        [sys.executable, "-B", "-c", script],
        cwd=str(run_dir),  # 用 run_dir 作为 cwd，避免算法相对路径污染插件目录
        stdout=log_handle,       # stdout + stderr 都直接写文件，不走管道，彻底消除管道阻塞
        stderr=subprocess.STDOUT,
        text=True,
        env=algorithm_subprocess_env(settings.STORAGE_ROOT),
        # 跨平台创建独立进程组（Linux: setsid / Windows: CREATE_NEW_PROCESS_GROUP）
        **create_subprocess_group_kwargs(),
    )
    _pid_file(run_dir).write_text(str(process.pid), encoding="utf-8")
    timeout_seconds = max(10, min(
        int(params.get("timeout_seconds") or settings.LAB_ALGORITHM_TIMEOUT_SECONDS),
        settings.MAX_LAB_TIMEOUT_SECONDS,
    ))
    started = time.time()
    try:
        while True:
            if _cancel_file(run_dir).exists():
                _terminate_process_group(process.pid)
                raise LabRunCancelled("算法运行已取消")
            if process.poll() is not None:
                break
            if time.time() - started > timeout_seconds:
                _terminate_process_group(process.pid)
                raise HTTPException(504, f"algorithm timed out after {timeout_seconds}s")
            time.sleep(0.2)
    finally:
        log_handle.close()
        try:
            _pid_file(run_dir).unlink(missing_ok=True)
        except Exception:
            pass

    if process.returncode != 0:
        try:
            tail = log_path.read_text(encoding="utf-8")[-500:]
        except Exception:
            tail = "algorithm failed"
        raise HTTPException(500, tail.strip() or "algorithm failed")
    # 结果由子进程直接写入 result.json，不再依赖 stdout 管道
    try:
        if result_path.exists():
            return json.loads(result_path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _execute_lab_run_body(
    *,
    run_id: str,
    run_dir: Path,
    plugin_dir: Path,
    manifest: dict[str, Any],
    input_path: Path,
    params: dict[str, Any],
    started_at: datetime,
) -> dict[str, Any]:
    algorithm_id = manifest["algorithm_id"]
    runtime = manifest.get("runtime", "python")
    meta = {
        "run_id": run_id,
        "algorithm_id": algorithm_id,
        "algorithm_type": manifest.get("algorithm_type"),
        "runtime": runtime,
        "status": "running",
        "error": None,
        "started_at": started_at.isoformat(),
        "finished_at": None,
        "run_dir": str(run_dir),
        "input_file": str(input_path),  # 供 _build_run_response 计算统一分选指标使用
        "outputs": {},
    }
    _write_run_meta(run_dir, meta)
    try:
        if runtime == "remote_agent":
            run_result = _run_remote_agent(manifest, run_dir, input_path, params)
        elif runtime in {"python", "plugin"}:
            run_result = _run_python_plugin(plugin_dir, manifest, run_dir, input_path, params)
        else:
            raise HTTPException(400, f"runtime {runtime!r} is not supported by lab runner")
        if _cancel_file(run_dir).exists():
            raise LabRunCancelled("算法运行已取消")
        run_result = dict(run_result or {})
        if manifest.get("algorithm_type") == "recognition":
            from app.services.recognition_normalization import (
                normalize_recognition_output,
                radar_library_binding_from_params,
            )
            from app.services.sorting_metrics import (
                _missing_recognition_metrics,
                compute_unified_recognition_metrics,
                merge_unified_recognition_metrics,
            )

            binding = radar_library_binding_from_params(params)
            output_value = run_result.get("output_file")
            if not output_value:
                raise ValueError("识别算法未返回 output_file")
            db = SessionLocal()
            try:
                normalized = normalize_recognition_output(
                    db,
                    Path(str(output_value)),
                    algorithm_id,
                    binding,
                )
            finally:
                db.close()

            metrics_path = run_dir / "metrics.json"
            metrics: dict[str, Any] = {}
            if metrics_path.exists():
                try:
                    metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
                except Exception:
                    metrics = {}

            truth_candidates = []
            native_output_value = run_result.get("native_output_file")
            if native_output_value:
                truth_candidates.append(Path(str(native_output_value)))
            if input_path.exists():
                truth_candidates.append(input_path)
            unified_rec = None
            for truth_source in truth_candidates:
                try:
                    candidate_metrics = compute_unified_recognition_metrics(truth_source, normalized.output_file)
                    if candidate_metrics.get("has_truth"):
                        unified_rec = candidate_metrics
                        break
                    if unified_rec is None:
                        unified_rec = candidate_metrics
                except Exception:
                    if unified_rec is None:
                        unified_rec = None
            if unified_rec is None:
                if truth_candidates:
                    unified_rec = _missing_recognition_metrics("compute_error")
                else:
                    unified_rec = _missing_recognition_metrics("sorting_input_missing")
            metrics = merge_unified_recognition_metrics(metrics, unified_rec)
            try:
                metrics_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass

            run_result.update(
                {
                    "output_file": str(normalized.output_file),
                    "raw_output_file": str(normalized.raw_output_file),
                    "radar_library_version_id": binding.version_id,
                    "radar_library_version": binding.version_no,
                    "mapped_count": normalized.mapped_count,
                    "recognized_model_count": normalized.recognized_model_count,
                    "unknown_count": normalized.unknown_count,
                    "accuracy": unified_rec.get("recognition_accuracy"),
                    "recognition_accuracy": unified_rec.get("recognition_accuracy"),
                    "recognition_rate": unified_rec.get("recognition_rate"),
                    "correct_emitters": unified_rec.get("correct_emitters"),
                    "total_emitters": unified_rec.get("total_emitters"),
                    "has_truth": unified_rec.get("has_truth"),
                    "truth_source": unified_rec.get("truth_source"),
                }
            )
        if manifest.get("algorithm_type") == "sorting":
            from app.services.sorting_metrics import enrich_sorting_output_truth

            output_value = run_result.get("output_file")
            if output_value:
                run_result["truth_enrichment"] = enrich_sorting_output_truth(
                    input_path,
                    Path(str(output_value)),
                )
        meta.update(
            {
                "status": "success",
                "error": None,
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "outputs": run_result or {},
            }
        )
        # 分选结果归档：把带伪标签的 PDW CSV 复制到 sorted_results/，供识别算法使用
        if manifest.get("algorithm_type") == "sorting":
            archive_path = _archive_sorting_result(run_dir, algorithm_id, run_result or {})
            if archive_path:
                meta["archived_to"] = archive_path
    except LabRunCancelled as exc:
        error = str(exc)
        meta.update(
            {
                "status": "cancelled",
                "error": error,
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "outputs": {},
            }
        )
    except Exception as exc:
        error = str(exc)
        if isinstance(exc, HTTPException):
            error = str(exc.detail)
        (run_dir / "error.txt").write_text(error, encoding="utf-8")
        (run_dir / "traceback.txt").write_text(traceback.format_exc(), encoding="utf-8")
        meta.update(
            {
                "status": "failed",
                "error": error,
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "outputs": {},
            }
        )
    _write_run_meta(run_dir, meta)
    return _build_run_response(run_dir, meta)


def _execute_lab_run(
    *,
    run_id: str,
    run_dir: Path,
    plugin_dir: Path,
    manifest: dict[str, Any],
    input_path: Path,
    params: dict[str, Any],
    started_at: datetime,
) -> dict[str, Any]:
    mark_algorithm_active()
    try:
        return _execute_lab_run_body(
            run_id=run_id,
            run_dir=run_dir,
            plugin_dir=plugin_dir,
            manifest=manifest,
            input_path=input_path,
            params=params,
            started_at=started_at,
        )
    finally:
        mark_algorithm_inactive()


@router.post("/runs", response_model=LabRunResponse, status_code=201)
def create_lab_run(
    background_tasks: BackgroundTasks,
    algorithm_id: str = Form(...),
    params: str = Form("{}"),
    async_mode: bool = Form(False),
    file: UploadFile = File(...),
    uploaded_model: UploadFile | None = File(None, alias="model_file"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # 学校归属鉴权：普通用户只能跑本学校的算法；admin 不限。
    from app.utils.school_algorithms import can_manage_algorithm
    if not can_manage_algorithm(user, algorithm_id):
        raise HTTPException(403, "权限不足：仅可运行本学校算法")
    # 清理旧 run（保留最近 20 个），失败不阻塞主流程
    try:
        _cleanup_old_lab_runs()
    except Exception:
        pass
    plugin_dir, manifest = _load_manifest(algorithm_id)
    submitted_params = _submitted_params(params, manifest)
    merged_params = dict(manifest.get("params", {}) or {})
    merged_params.update(_registry_params(algorithm_id))
    merged_params.update(submitted_params)
    from app.utils.algorithm_params import normalize_parameter_contracts, validate_parameter_values

    try:
        validate_parameter_values(normalize_parameter_contracts(manifest), merged_params)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if manifest.get("algorithm_type") == "recognition":
        from app.services.recognition_normalization import (
            RecognitionNormalizationError,
            apply_radar_library_binding,
            bind_published_radar_library,
        )

        try:
            merged_params = apply_radar_library_binding(
                merged_params,
                bind_published_radar_library(db),
            )
        except RecognitionNormalizationError as exc:
            raise HTTPException(409, str(exc)) from exc

    try:
        filename = safe_upload_name(file.filename or "input.csv", SUPPORTED_EXTENSIONS)
        model_filename = (
            safe_upload_name(uploaded_model.filename, MODEL_EXTENSIONS)
            if uploaded_model is not None and uploaded_model.filename
            else None
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    run_id = gen_id("LAB")
    run_dir = _lab_run_dir(run_id)
    run_dir.mkdir(parents=True, exist_ok=False)
    input_path = safe_child_path(run_dir, filename)
    model_dir: Path | None = None
    model_path: Path | None = None
    try:
        copy_upload_limited(file.file, input_path, settings.MAX_FILE_SIZE_BYTES)
        # 对 CSV/xlsx 输入做字段归一化（复用主流程 data.py 的别名映射），
        # 让用户上传的原始数据（列名可能是 toa/TOA/到达时间 等各种形式）
        # 也能被算法直接消费。
        _normalize_input_columns(input_path)
        _validate_lab_input_file(manifest, input_path)
        if model_filename is not None and uploaded_model is not None:
            model_dir = safe_child_path(run_dir, "uploaded_models")
            model_dir.mkdir(parents=True, exist_ok=True)
            model_path = safe_child_path(model_dir, model_filename)
            copy_upload_limited(
                uploaded_model.file,
                model_path,
                settings.MAX_FILE_SIZE_BYTES,
            )
            merged_params["model_path"] = str(model_path)
    except HTTPException:
        if model_path is not None:
            model_path.unlink(missing_ok=True)
        if model_dir is not None:
            try:
                model_dir.rmdir()
            except OSError:
                pass
        input_path.unlink(missing_ok=True)
        try:
            run_dir.rmdir()
        except OSError:
            pass
        raise
    except ValueError as exc:
        if model_path is not None:
            model_path.unlink(missing_ok=True)
        if model_dir is not None:
            try:
                model_dir.rmdir()
            except OSError:
                pass
        input_path.unlink(missing_ok=True)
        try:
            run_dir.rmdir()
        except OSError:
            pass
        status_code = 413 if str(exc) == "文件过大" else 400
        raise HTTPException(status_code, str(exc)) from exc
    (run_dir / "params.json").write_text(json.dumps(merged_params, ensure_ascii=False, indent=2), encoding="utf-8")

    started_at = datetime.now(timezone.utc)
    meta = {
        "run_id": run_id,
        "algorithm_id": algorithm_id,
        "algorithm_type": manifest.get("algorithm_type"),
        "runtime": manifest.get("runtime", "python"),
        "status": "queued" if async_mode else "running",
        "error": None,
        "started_at": started_at.isoformat(),
        "finished_at": None,
        "run_dir": str(run_dir),
        "outputs": {},
    }
    _write_run_meta(run_dir, meta)
    if async_mode:
        # 用 starlette 的线程池调度，避免同步阻塞占用事件循环
        from starlette.concurrency import run_in_threadpool
        background_tasks.add_task(
            run_in_threadpool,
            _execute_lab_run,
            run_id=run_id,
            run_dir=run_dir,
            plugin_dir=plugin_dir,
            manifest=manifest,
            input_path=input_path,
            params=merged_params,
            started_at=started_at,
        )
        return _build_run_response(run_dir, meta)

    response = _execute_lab_run(
        run_id=run_id,
        run_dir=run_dir,
        plugin_dir=plugin_dir,
        manifest=manifest,
        input_path=input_path,
        params=merged_params,
        started_at=started_at,
    )
    if response.get("status") == "failed":
        raise HTTPException(500, response.get("error") or "algorithm failed")
    return response


@router.get("/runs/{run_id}", response_model=LabRunResponse)
def get_lab_run(run_id: str, user: User = Depends(get_current_user)):
    run_dir = _lab_run_dir(run_id)
    meta_path = run_dir / "run.json"
    if not meta_path.exists():
        raise HTTPException(404, "lab run not found")
    meta = _read_run_meta(run_dir)
    if not meta:
        raise HTTPException(409, "lab run metadata is being written; please retry")
    meta = _repair_stale_lab_run(run_dir, meta)
    return _build_run_response(run_dir, meta)


@router.post("/runs/{run_id}/cancel", response_model=LabRunResponse)
def cancel_lab_run(run_id: str, user: User = Depends(get_current_user)):
    run_dir = _lab_run_dir(run_id)
    meta_path = run_dir / "run.json"
    if not meta_path.exists():
        raise HTTPException(404, "lab run not found")

    meta = _read_run_meta(run_dir)
    status = str(meta.get("status") or "").lower()
    if status in {"success", "failed", "cancelled"}:
        return _build_run_response(run_dir, meta)

    _cancel_file(run_dir).write_text(datetime.now(timezone.utc).isoformat(), encoding="utf-8")
    pid_path = _pid_file(run_dir)
    if pid_path.exists():
        try:
            pid = int(pid_path.read_text(encoding="utf-8").strip())
            _terminate_process_group(pid)
        except Exception:
            pass

    meta = _merge_run_meta(
        run_dir,
        {
            "status": "cancelled",
            "error": "算法运行已取消",
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "outputs": meta.get("outputs") or {},
        },
    )
    return _build_run_response(run_dir, meta)


@router.get("/runs/{run_id}/download")
def download_run_output(run_id: str, type: str = "result", user: User = Depends(get_current_user)):
    from fastapi.responses import FileResponse
    run_dir = _lab_run_dir(run_id)
    meta_path = run_dir / "run.json"
    if not meta_path.exists():
        raise HTTPException(404, "lab run not found")
    meta = _read_run_meta(run_dir)
    if not meta:
        raise HTTPException(409, "lab run metadata is being written; please retry")
    outputs = meta.get("outputs", {}) if isinstance(meta.get("outputs"), dict) else {}
    # 清洗算法：type=noise 时下载噪声文件
    if type == "noise":
        noise_path = run_dir / "noise.csv"
        if noise_path.exists():
            return FileResponse(path=str(noise_path), filename="noise.csv", media_type="text/csv",
                                headers={"Content-Disposition": "attachment; filename=noise.csv"})
        raise HTTPException(404, "噪声文件不存在")
    output_file_str = outputs.get("output_file", "")
    if not output_file_str:
        for pattern in ("*_sorting_result.csv", "*_recognition_result.csv", "clean_result.csv"):
            candidates = list(run_dir.glob(pattern))
            if candidates and candidates[0].exists():
                output_file_str = str(candidates[0])
                break
    if not output_file_str:
        raise HTTPException(404, "该运行没有可下载的输出文件")
    output_file = Path(output_file_str)
    if not output_file.exists():
        raise HTTPException(404, "输出文件不存在")
    return FileResponse(
        path=str(output_file),
        filename=output_file.name,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={output_file.name}"},
    )
