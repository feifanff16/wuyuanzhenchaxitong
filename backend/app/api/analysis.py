"""分析执行 API。"""

import csv
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.ws import broadcast_progress_sync
from app.core.database import SessionLocal, get_db
from app.core.config import settings
from app.core.auth import get_current_user, require_task_owner
from app.models.user import User
from app.models.task import Task
from app.models.algorithm import AlgorithmRunRecord
from app.models.emitter import EmitterActivity, EmitterInfo
from app.models.result import SortingResult, RecognitionResult
from app.schemas.analysis import (
    AnalysisAlgorithmsResponse, AnalysisCancelResponse, AnalysisLogResponse,
    AnalysisRunRequest, AnalysisRunStartedResponse, AnalysisStatusResponse,
)
from app.services.algorithm_scheduler import release_algorithm_slot, try_acquire_algorithm_slot
from app.services.recognition_normalization import (
    apply_radar_library_binding,
    bind_published_radar_library,
    normalize_recognition_output,
)
from app.utils.algorithm_registry import AlgorithmPlugin, AlgorithmRegistry
from app.utils.storage import ensure_algorithm_run_dir, ensure_task_dirs, get_task_dir

router = APIRouter(prefix="/api/tasks/{task_id}/analysis", tags=["分析"])

STEP_NAMES = {
    "quality_check": "数据质量检查",
    "preprocess": "数据预处理",
    "sorting": "脉冲分选",
    "recognition": "辐射源识别",
    "history_match": "历史目标比对",
    "persist": "结果入库",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _task_log_path(task_id: str) -> Path:
    """当前任务的最新日志路径（符号链接式：latest.log 始终指向最近一次运行）。"""
    dirs = ensure_task_dirs(task_id)
    return Path(dirs["logs"]) / "latest.log"


def _cancel_flag_path(task_id: str) -> Path:
    dirs = ensure_task_dirs(task_id)
    return Path(dirs["logs"]) / ".cancel"


def _request_cancel(task_id: str) -> None:
    """创建取消标志文件，流水线轮询到后会终止子进程。"""
    _cancel_flag_path(task_id).touch()


def _cancel_requested(task_id: str) -> bool:
    return _cancel_flag_path(task_id).exists()


def _clear_cancel(task_id: str) -> None:
    try:
        _cancel_flag_path(task_id).unlink(missing_ok=True)
    except Exception:
        pass


def _write_log(task_id: str, level: str, message: str) -> None:
    """追加写一条 JSON Lines 日志。

    重要：不再 unlink 旧日志。每次新分析只在 latest.log 追加，并打一个 "run_start"
    分隔标记，历史日志可完整追溯（todo #5: 日志不会被刷新掉）。

    time 字段用本地时区时间（带 +08:00 偏移），便于前端直接展示。
    DB 字段仍用 UTC（_now() 不变），只改日志展示。
    """
    path = _task_log_path(task_id)
    from datetime import datetime as _dt
    local_time = _dt.now().astimezone()
    item = {"time": local_time.isoformat(), "level": level, "message": message}
    with path.open("a", encoding="utf-8") as output:
        output.write(json.dumps(item, ensure_ascii=False) + "\n")


def _build_steps_state(
    statuses: dict[str, str],
    current_step: str | None = None,
    percent: int = 0,
) -> str:
    payload = {
        "current_step": current_step,
        "percent": percent,
        "steps": [
            {"name": key, "label": label, "status": statuses.get(key, "pending")}
            for key, label in STEP_NAMES.items()
        ],
        "started_at": _now().isoformat(),
    }
    return json.dumps(payload, ensure_ascii=False)


def _set_steps(task: Task, statuses: dict[str, str], current_step: str | None = None, percent: int = 0) -> None:
    task.analysis_state = _build_steps_state(statuses, current_step, percent)


def _claim_task_for_analysis(db: Session, task_id: str, analysis_state: str) -> bool:
    """Atomically move one eligible task into preprocessing.

    The conditional UPDATE closes the gap between the initial status check and
    commit, so two stale sessions cannot start pipelines for the same task.
    """
    updated = (
        db.query(Task)
        .filter(
            Task.task_id == task_id,
            Task.status.in_(("data_imported", "completed", "failed")),
        )
        .update(
            {
                Task.task_time: _now(),
                Task.status: "preprocessing",
                Task.analysis_state: analysis_state,
            },
            synchronize_session=False,
        )
    )
    return updated == 1


def _read_steps(task: Task) -> dict:
    if not task.analysis_state:
        return {"current_step": None, "percent": 0, "steps": []}
    try:
        return json.loads(task.analysis_state)
    except json.JSONDecodeError:
        return {"current_step": None, "percent": 0, "steps": []}


SORTING_OUTPUT_FIELDS = {
    "pulse_index", "toa_s", "rf_MHz", "pw_us", "pa_dBm", "doa_deg", "emitter_cluster_id", "confidence",
}
RECOGNITION_OUTPUT_FIELDS = {
    "emitter_cluster_id", "radar_type", "work_mode", "frequency_range_MHz",
    "pw_range_us", "pri_feature", "doa_range_deg", "confidence",
}


class AnalysisCancelled(Exception):
    """用户主动取消分析时抛出。"""


# 跨平台进程组终止（Windows: taskkill /T；Linux: killpg）
from app.utils.platform_process import (
    algorithm_subprocess_env,
    create_subprocess_group_kwargs,
    terminate_subprocess_group as _terminate_process_group,
)
from app.utils.safe_subprocess import popen_checked


def _run_plugin(plugin: AlgorithmPlugin, config: dict, task_id: str, timeout_seconds: int = settings.ALGORITHM_TIMEOUT_SECONDS) -> dict:
    """子进程调用算法插件，支持取消。

    与 v1 的 旧版同步阻塞调用不同，这里用 Popen + start_new_session
    创建独立进程组，主循环每 0.5s 检查一次取消标志，发现取消就 killpg。
    """
    if plugin.runtime == "remote_agent":
        raise HTTPException(
            501,
            "remote_agent 类型算法仅在参数验证实验室可用，一键分析的远程执行尚未启用",
        )

    module_path = (plugin.path / plugin.entry).resolve()
    if not module_path.exists():
        raise HTTPException(500, f"算法入口不存在：{plugin.algorithm_name}（{plugin.algorithm_id}）")

    config_json = json.dumps(config, ensure_ascii=False)
    result_path = Path(config["output_dir"]) / "result.json"
    script = (
        "import importlib.util, json, pathlib, sys\n"
        f"entry = pathlib.Path({str(module_path)!r})\n"
        f"config = json.loads({config_json!r})\n"
        "spec = importlib.util.spec_from_file_location('analysis_algorithm', entry)\n"
        "if not spec or not spec.loader:\n"
        "    raise RuntimeError(f'无法加载算法入口：{entry}')\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "sys.path.insert(0, str(entry.parent))\n"
        "spec.loader.exec_module(module)\n"
        "if not hasattr(module, 'run'):\n"
        "    raise RuntimeError(f'算法缺少 run(config) 函数：{entry}')\n"
        "result = module.run(config)\n"
        f"pathlib.Path({str(result_path)!r}).write_text(json.dumps(result or {{}}, ensure_ascii=False), encoding='utf-8')\n"
    )

    # 启动前先检查一次取消（避免用户在 sorting 跑完后、recognition 启动前点取消被忽略）。
    if _cancel_requested(task_id):
        raise AnalysisCancelled()

    # stdout+stderr 直接写日志文件，不走管道，彻底消除管道缓冲区阻塞
    run_log = Path(config["output_dir"]) / "run.log"
    log_handle = run_log.open("w", encoding="utf-8")
    process = popen_checked(
        [sys.executable, "-B", "-c", script],
        cwd=str(Path(config["output_dir"]).resolve()),
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        text=True,
        env=algorithm_subprocess_env(settings.STORAGE_ROOT),
        **create_subprocess_group_kwargs(),
    )
    try:
        started = time.time()
        while True:
            if _cancel_requested(task_id):
                _terminate_process_group(process.pid)
                raise AnalysisCancelled()
            try:
                process.wait(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                if time.time() - started > timeout_seconds:
                    _terminate_process_group(process.pid)
                    raise RuntimeError(f"算法 {plugin.algorithm_id} 运行超时（{timeout_seconds}s）")
    except AnalysisCancelled:
        raise
    except Exception:
        _terminate_process_group(process.pid)
        raise
    finally:
        log_handle.close()

    if process.returncode != 0:
        try:
            detail = run_log.read_text(encoding="utf-8")[-1000:].strip()
        except Exception:
            detail = ""
        if not detail:
            detail = "算法执行失败"
        raise RuntimeError(detail[:4000])
    try:
        if result_path.exists():
            return json.loads(result_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(
            f"算法 {plugin.algorithm_id} 返回的 JSON 无效"
        ) from exc
    return {}


def _validate_csv_fields(csv_path: Path, required_fields: set[str], algorithm_id: str) -> None:
    if not csv_path.exists():
        raise RuntimeError(f"算法 {algorithm_id} 未生成输出文件：{csv_path}")
    with csv_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        fields = set(reader.fieldnames or [])
    missing = sorted(required_fields - fields)
    if missing:
        raise RuntimeError(f"算法 {algorithm_id} 输出缺少必要列：{', '.join(missing)}")


def _merged_params(plugin: AlgorithmPlugin, params: dict | None) -> dict:
    merged = dict(plugin.params)
    if params:
        merged.update(params)
    return merged


def _param_audit_summary(params: dict) -> str:
    if not params:
        return "{}"
    text = json.dumps(params, ensure_ascii=False, sort_keys=True)
    return text if len(text) <= 1200 else text[:1197] + "..."


def _bulk_insert_sorting(db: Session, task_id: str, run_id: str, csv_path: Path) -> int:
    """批量插入分选结果。使用 raw connection 做 PRAGMA 优化（事务外才生效）。"""
    from app.core.database import engine
    raw_conn = engine.raw_connection()
    try:
        raw_conn.execute("PRAGMA synchronous=OFF")
        raw_conn.execute("PRAGMA journal_mode=MEMORY")
    except Exception:
        pass
    try:
        count = 0
        batch = []
        with csv_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
            reader = csv.DictReader(source)
            for row in reader:
                row_no = count + len(batch) + 1
                batch.append(SortingResult(
                    result_id=f"SR_{run_id[4:]}_{row_no:08d}",
                    task_id=task_id,
                    run_id=run_id,
                    pulse_index=int(float(row.get("pulse_index", 0) or 0)),
                    toa_s=float(row.get("toa_s", 0) or 0),
                    rf_MHz=float(row.get("rf_MHz", 0) or 0),
                    pw_us=float(row.get("pw_us", 0) or 0),
                    pa_dBm=float(row.get("pa_dBm", 0) or 0),
                    doa_deg=float(row.get("doa_deg", 0) or 0),
                    emitter_cluster_id=row.get("emitter_cluster_id"),
                    confidence=float(row.get("confidence", 0) or 0),
                    is_confirmed=False,
                ))
                if len(batch) >= 50000:
                    db.bulk_save_objects(batch)
                    count += len(batch)
                    batch.clear()
                    db.flush()
                    if _cancel_requested(task_id):
                        raise AnalysisCancelled()
            if batch:
                db.bulk_save_objects(batch)
                count += len(batch)
                db.flush()
        return count
    finally:
        try:
            raw_conn.execute("PRAGMA synchronous=NORMAL")
            raw_conn.close()
        except Exception:
            pass


def _bulk_insert_recognition(db: Session, task_id: str, run_id: str, csv_path: Path) -> int:
    """批量插入识别结果。"""
    from app.core.database import engine
    raw_conn = engine.raw_connection()
    try:
        raw_conn.execute("PRAGMA synchronous=OFF")
        raw_conn.execute("PRAGMA journal_mode=MEMORY")
    except Exception:
        pass
    try:
        count = 0
        batch = []
        with csv_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
            reader = csv.DictReader(source)
            for row in reader:
                row_no = count + len(batch) + 1
                def optional_int(name: str) -> int | None:
                    value = str(row.get(name, "") or "").strip()
                    if not value:
                        return None
                    try:
                        parsed = float(value)
                    except ValueError:
                        return None
                    return int(parsed) if parsed.is_integer() else None

                batch.append(RecognitionResult(
                    result_id=f"RR_{run_id[4:]}_{row_no:08d}",
                    task_id=task_id,
                    run_id=run_id,
                    emitter_cluster_id=row.get("emitter_cluster_id"),
                    predicted_radar_id=optional_int("predicted_radar_id"),
                    canonical_name=row.get("canonical_name") or None,
                    display_name=row.get("display_name") or None,
                    platform_type=row.get("platform_type") or None,
                    is_unknown=str(row.get("is_unknown", "")).strip().lower() in {"1", "true", "yes"},
                    raw_class_index=optional_int("raw_class_index"),
                    raw_algorithm_label=row.get("raw_algorithm_label") or None,
                    radar_library_version=optional_int("radar_library_version"),
                    mapping_status=row.get("mapping_status") or None,
                    algorithm_id=row.get("algorithm_id") or None,
                    emitter_type=row.get("emitter_type"),
                    radar_type=row.get("radar_type"),
                    work_mode=row.get("work_mode"),
                    frequency_range_MHz=row.get("frequency_range_MHz"),
                    pw_range_us=row.get("pw_range_us"),
                    pri_feature=row.get("pri_feature"),
                    doa_range_deg=row.get("doa_range_deg"),
                    confidence=float(row.get("confidence", 0) or 0),
                    matched_target_id=row.get("matched_target_id") or None,
                    is_confirmed=False,
                ))
                if len(batch) >= 10000:
                    db.bulk_save_objects(batch)
                    count += len(batch)
                    batch.clear()
                    db.flush()
                    if _cancel_requested(task_id):
                        raise AnalysisCancelled()
            if batch:
                db.bulk_save_objects(batch)
                count += len(batch)
                db.flush()
        return count
    finally:
        try:
            raw_conn.execute("PRAGMA synchronous=NORMAL")
            raw_conn.close()
        except Exception:
            pass


def _auto_emitter_id(task_id: str, cluster_id: str) -> str:
    safe_task = "".join(ch if ch.isalnum() else "_" for ch in task_id)
    safe_cluster = "".join(ch if ch.isalnum() else "_" for ch in cluster_id)
    return f"EM_{safe_task}_{safe_cluster}"[:64]


def _sync_emitters_from_recognition(db: Session, task_id: str, run_id: str) -> int:
    now = _now()
    synced = 0
    db.query(EmitterActivity).filter(EmitterActivity.task_id == task_id).delete(synchronize_session=False)
    results = db.query(RecognitionResult).filter(
        RecognitionResult.task_id == task_id,
        RecognitionResult.run_id == run_id,
    ).all()
    for result in results:
        emitter_id = _auto_emitter_id(task_id, result.emitter_cluster_id)
        emitter = db.query(EmitterInfo).filter(EmitterInfo.emitter_id == emitter_id).first()
        if not emitter:
            emitter = EmitterInfo(
                emitter_id=emitter_id,
                first_seen_at=now,
                appear_count=0,
                is_confirmed_target=False,
            )
            db.add(emitter)

        # 保留人工已确认的目标标记：历史回溯重分析时不应覆盖用户的人工标注（todo #10 加固）。
        confirmed_before = bool(emitter.is_confirmed_target)
        emitter.emitter_name = f"{result.emitter_cluster_id} {result.emitter_type or '未知目标'}"
        emitter.emitter_type = result.emitter_type
        emitter.radar_type = result.radar_type
        emitter.work_mode = result.work_mode
        emitter.frequency_range_MHz = result.frequency_range_MHz
        emitter.pw_range_us = result.pw_range_us
        emitter.pri_feature = result.pri_feature
        emitter.doa_range_deg = result.doa_range_deg
        emitter.last_seen_at = now
        emitter.is_confirmed_target = confirmed_before
        emitter.description = f"由任务 {task_id} 的一键分析结果自动更新"

        activity = EmitterActivity(
            emitter_id=emitter_id,
            task_id=task_id,
            appear_time=now,
            frequency_range_MHz=result.frequency_range_MHz,
            doa_range_deg=result.doa_range_deg,
        )
        db.add(activity)
        result.matched_target_id = emitter_id
        synced += 1
        # 同步目标库也可能循环很多次，每 50 个检查一次取消
        if synced % 50 == 0 and _cancel_requested(task_id):
            raise AnalysisCancelled()

    db.flush()
    # 批量更新 appear_count，消除第二轮 N+1
    if results:
        all_emitter_ids = {_auto_emitter_id(task_id, r.emitter_cluster_id) for r in results}
        from sqlalchemy import func as _func
        count_map = {
            row[0]: int(row[1] or 0)
            for row in db.query(
                EmitterActivity.emitter_id,
                _func.count(EmitterActivity.activity_id),
            )
            .filter(EmitterActivity.emitter_id.in_(all_emitter_ids))
            .group_by(EmitterActivity.emitter_id)
            .all()
        }
        emitter_map = {
            e.emitter_id: e
            for e in db.query(EmitterInfo).filter(EmitterInfo.emitter_id.in_(all_emitter_ids)).all()
        }
        for emitter_id in all_emitter_ids:
            emitter = emitter_map.get(emitter_id)
            if emitter:
                emitter.appear_count = count_map.get(emitter_id, 0)
    return synced


def _active_analysis_input_file(task_id: str) -> Path:
    task_dir = Path(get_task_dir(task_id))
    filtered_file = task_dir / "standard" / "filtered_pdw.csv"
    if filtered_file.exists():
        return filtered_file
    return task_dir / "standard" / "standard_pdw.csv"


def _compute_and_merge_sorting_metrics(
    input_file: Path,
    sorting_output: Path,
    sorting_output_dir: Path,
    algorithm_id: str,
) -> dict:
    """平台层统一计算分选指标，合并算法自报 metrics，回写 metrics.json。

    返回合并后的 metrics 字典。失败时返回最小可用字段，不抛异常（不影响主流程）。
    """
    from app.services.sorting_metrics import (
        build_missing_sorting_metrics,
        compute_unified_sorting_metrics,
        merge_unified_metrics,
    )

    # 算法自报 metrics（若写了 metrics.json）
    algo_metrics: dict = {}
    for metrics_path in [sorting_output_dir / "metrics.json", sorting_output.parent / "metrics.json"]:
        if metrics_path.exists():
            try:
                algo_metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
                break
            except Exception:
                pass

    # 平台层统一计算
    try:
        unified = compute_unified_sorting_metrics(input_file, sorting_output)
    except Exception:
        unified = build_missing_sorting_metrics("compute_error")

    merged = merge_unified_metrics(algo_metrics, unified)

    # 回写合并后的 metrics.json 到算法输出目录（覆盖算法自报版本，作为前端查询源）
    try:
        target = sorting_output_dir / "metrics.json"
        target.write_text(json.dumps(merged, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    except Exception:
        pass

    return merged


def _compute_and_merge_recognition_metrics(
    sorting_output: Path,
    recognition_output: Path,
    recognition_output_dir: Path,
    mapping_metrics: dict,
) -> dict:
    from app.services.sorting_metrics import (
        _missing_recognition_metrics,
        compute_unified_recognition_metrics,
        merge_unified_recognition_metrics,
    )

    algorithm_metrics: dict = {}
    metrics_path = recognition_output_dir / "metrics.json"
    if metrics_path.exists():
        try:
            algorithm_metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
        except Exception:
            algorithm_metrics = {}
    try:
        unified = compute_unified_recognition_metrics(sorting_output, recognition_output)
    except Exception:
        unified = _missing_recognition_metrics("compute_error")
    merged = merge_unified_recognition_metrics(algorithm_metrics, unified)
    merged.update(mapping_metrics)
    metrics_path.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    return merged


def _emit_progress(task_id: str, step: str | None, percent: int, message: str, event: str = "progress") -> None:
    """通过 WebSocket 推送进度，失败不影响主流程。"""
    try:
        broadcast_progress_sync(task_id, {
            "event": event,
            "step": step,
            "percent": percent,
            "message": message,
            "task_id": task_id,
        })
    except Exception as exc:
        # 推送失败不能影响分析本身，但必须留下可诊断记录。
        try:
            _write_log(task_id, "WARNING", f"进度推送失败：{exc}")
        except Exception:
            pass


def _execute_analysis_pipeline(task_id: str, params: dict | None = None, algorithm_ids: dict | None = None) -> None:
    db = SessionLocal()
    statuses = {key: "pending" for key in STEP_NAMES}
    _clear_cancel(task_id)
    try:
        task = db.query(Task).filter(Task.task_id == task_id).first()
        if not task:
            return

        input_file = _active_analysis_input_file(task_id)
        if not input_file.exists():
            raise RuntimeError("未找到标准化数据文件 standard_pdw.csv，请重新导入数据")

        dirs = ensure_task_dirs(task_id)
        registry = AlgorithmRegistry(Path(settings.ALGORITHM_ROOT))
        selected_ids = algorithm_ids or {}
        sorting_plugin = registry.resolve("sorting", selected_ids.get("sorting"))
        recognition_plugin = registry.resolve("recognition", selected_ids.get("recognition"))
        radar_library_binding = bind_published_radar_library(db)
        sorting_run = AlgorithmRunRecord(
            task_id=task_id,
            algorithm_id=sorting_plugin.algorithm_id,
            algorithm_version=sorting_plugin.version,
            algorithm_type="sorting",
            input_file_path=str(input_file),
            log_path=str(_task_log_path(task_id)),
            status="running",
            start_time=_now(),
        )
        recognition_run = AlgorithmRunRecord(
            task_id=task_id,
            algorithm_id=recognition_plugin.algorithm_id,
            algorithm_version=recognition_plugin.version,
            algorithm_type="recognition",
            log_path=str(_task_log_path(task_id)),
            status="pending",
        )
        db.add(sorting_run)
        db.add(recognition_run)

        task.status = "preprocessing"
        statuses["quality_check"] = "completed"
        statuses["preprocess"] = "completed"
        _set_steps(task, statuses, "sorting", 30)
        db.commit()
        sorting_output_dir = Path(ensure_algorithm_run_dir(
            task_id,
            "sorting",
            sorting_plugin.algorithm_id,
            sorting_run.run_id,
        ))
        recognition_output_dir = Path(ensure_algorithm_run_dir(
            task_id,
            "recognition",
            recognition_plugin.algorithm_id,
            recognition_run.run_id,
        ))
        # 注意：不再 unlink 日志文件。每次分析在 latest.log 追加一条 run_start 标记，历史可追溯。
        _write_log(task_id, "INFO", f"===== 开始运行：分选算法={sorting_plugin.algorithm_id}，识别算法={recognition_plugin.algorithm_id} =====")
        _write_log(task_id, "INFO", f"数据质量检查完成；开始脉冲分选（{sorting_plugin.algorithm_id}）")
        _emit_progress(task_id, "sorting", 30, f"开始脉冲分选（{sorting_plugin.algorithm_name}）")

        statuses["sorting"] = "running"
        _set_steps(task, statuses, "sorting", 45)
        task.status = "analyzing"
        db.commit()
        sorting_params = _merged_params(sorting_plugin, (params or {}).get("sorting"))
        _write_log(task_id, "INFO", f"分选参数：{_param_audit_summary(sorting_params)}")
        sorting_result = _run_plugin(sorting_plugin, {
            "task_id": task_id,
            "run_id": sorting_run.run_id,
            "input_file": str(input_file),
            "output_dir": str(sorting_output_dir),
            "params": sorting_params,
            "algorithm": sorting_plugin.manifest,
        }, task_id)
        sorting_output = Path(sorting_result["output_file"])
        _validate_csv_fields(sorting_output, SORTING_OUTPUT_FIELDS, sorting_plugin.algorithm_id)
        from app.services.sorting_metrics import enrich_sorting_output_truth

        truth_info = enrich_sorting_output_truth(input_file, sorting_output)
        sorting_result["truth_enrichment"] = truth_info
        _write_log(task_id, "INFO", f"分选真值保留：{truth_info}")
        sorting_run.output_file_path = str(sorting_output)
        sorting_run.status = "success"
        sorting_run.end_time = _now()
        statuses["sorting"] = "completed"
        _set_steps(task, statuses, "recognition", 65)
        db.commit()

        # 分选完成后、识别启动前检查取消
        if _cancel_requested(task_id):
            raise AnalysisCancelled()

        # 平台层统一计算分选准确率（todo #2）。算法自报 metrics 与平台统一值合并后
        # 写入 metrics.json，前端结果页和验证页按统一字段（accuracy/sorting_rate）展示。
        sorting_metrics = _compute_and_merge_sorting_metrics(
            input_file, sorting_output, sorting_output_dir, sorting_plugin.algorithm_id,
        )
        _write_log(
            task_id, "INFO",
            f"脉冲分选完成（{sorting_plugin.algorithm_id}）；"
            f"簇数={sorting_metrics.get('pred_cluster_count')}，"
            f"准确率={sorting_metrics.get('accuracy')}，利用率={sorting_metrics.get('utilization')}",
        )
        _emit_progress(
            task_id, "recognition", 65,
            f"分选完成（共 {sorting_metrics.get('pred_cluster_count')} 个簇，"
            f"准确率 {sorting_metrics.get('accuracy') if sorting_metrics.get('has_truth') else '无真值'}），开始辐射源识别",
        )

        statuses["recognition"] = "running"
        _set_steps(task, statuses, "recognition", 75)
        recognition_run.status = "running"
        recognition_run.start_time = _now()
        recognition_run.input_file_path = str(sorting_output)
        db.commit()
        recognition_params = _merged_params(recognition_plugin, (params or {}).get("recognition"))
        recognition_params = apply_radar_library_binding(
            recognition_params,
            radar_library_binding,
        )
        _write_log(task_id, "INFO", f"识别参数：{_param_audit_summary(recognition_params)}")
        recognition_result = _run_plugin(recognition_plugin, {
            "task_id": task_id,
            "run_id": recognition_run.run_id,
            "input_file": str(sorting_output),
            "output_dir": str(recognition_output_dir),
            "params": recognition_params,
            "algorithm": recognition_plugin.manifest,
        }, task_id)
        recognition_output = Path(recognition_result["output_file"])
        normalized = normalize_recognition_output(
            db,
            recognition_output,
            recognition_plugin.algorithm_id,
            radar_library_binding,
        )
        recognition_output = normalized.output_file
        recognition_result.update(
            {
                "output_file": str(recognition_output),
                "raw_output_file": str(normalized.raw_output_file),
                "radar_library_version_id": radar_library_binding.version_id,
                "radar_library_version": radar_library_binding.version_no,
                "mapped_count": normalized.mapped_count,
                "unknown_count": normalized.unknown_count,
                "emitters_recognized": normalized.recognized_model_count,
            }
        )
        _validate_csv_fields(recognition_output, RECOGNITION_OUTPUT_FIELDS, recognition_plugin.algorithm_id)
        recognition_metrics = _compute_and_merge_recognition_metrics(
            sorting_output,
            recognition_output,
            recognition_output_dir,
            {
                "radar_library_version_id": radar_library_binding.version_id,
                "radar_library_version": radar_library_binding.version_no,
                "mapped_count": normalized.mapped_count,
                "unknown_count": normalized.unknown_count,
                "emitters_recognized": normalized.recognized_model_count,
            },
        )
        recognition_run.output_file_path = str(recognition_output)
        recognition_run.status = "success"
        recognition_run.end_time = _now()
        statuses["recognition"] = "completed"
        statuses["history_match"] = "completed"
        statuses["persist"] = "running"
        _set_steps(task, statuses, "persist", 90)
        db.commit()
        _write_log(
            task_id,
            "INFO",
            f"辐射源识别完成（{recognition_plugin.algorithm_id}）；"
            f"型号库=v{radar_library_binding.version_no}，"
            f"识别辐射源数={normalized.recognized_model_count}，"
            f"准确率={recognition_metrics.get('recognition_accuracy')}",
        )
        _emit_progress(task_id, "persist", 90, "识别完成，正在保存结果")

        # persist 阶段开始前再检查一次取消（识别算法刚结束、还没入库）
        if _cancel_requested(task_id):
            raise AnalysisCancelled()

        sorting_count = _bulk_insert_sorting(db, task_id, sorting_run.run_id, sorting_output)
        # 分选入库完成后（耗时最长的一步），再次检查取消
        if _cancel_requested(task_id):
            raise AnalysisCancelled()
        recognition_count = _bulk_insert_recognition(db, task_id, recognition_run.run_id, recognition_output)
        db.query(SortingResult).filter(
            SortingResult.task_id == task_id,
            SortingResult.run_id != sorting_run.run_id,
        ).delete(synchronize_session=False)
        db.query(RecognitionResult).filter(
            RecognitionResult.task_id == task_id,
            RecognitionResult.run_id != recognition_run.run_id,
        ).delete(synchronize_session=False)
        target_count = _sync_emitters_from_recognition(db, task_id, recognition_run.run_id)
        statuses["persist"] = "completed"
        _set_steps(task, statuses, None, 100)
        task.status = "completed"
        db.commit()
        _write_log(task_id, "INFO", f"结果已保存：分选 {sorting_count} 条，识别 {recognition_count} 条，目标 {target_count} 个")
        _emit_progress(task_id, None, 100, "分析完成", event="completed")
    except AnalysisCancelled:
        db.rollback()
        task = db.query(Task).filter(Task.task_id == task_id).first()
        if task:
            statuses = {key: ("cancelled" if v == "running" else v) for key, v in statuses.items()}
            task.status = "failed"
            _set_steps(task, statuses, None, 0)
        for run in db.query(AlgorithmRunRecord).filter(AlgorithmRunRecord.task_id == task_id, AlgorithmRunRecord.status == "running").all():
            run.status = "cancelled"
            run.error_message = "用户主动取消"
            run.end_time = _now()
        db.commit()
        _write_log(task_id, "WARNING", "用户主动取消分析")
        _emit_progress(task_id, None, 0, "分析已取消", event="cancelled")
    except Exception as exc:
        db.rollback()
        task = db.query(Task).filter(Task.task_id == task_id).first()
        if task:
            task.status = "failed"
            _set_steps(task, statuses, None, 0)
        for run in db.query(AlgorithmRunRecord).filter(AlgorithmRunRecord.task_id == task_id, AlgorithmRunRecord.status == "running").all():
            run.status = "failed"
            run.error_message = str(exc)[:1000]
            run.end_time = _now()
        db.commit()
        _write_log(task_id, "ERROR", f"分析失败：{exc}")
        _emit_progress(task_id, None, 0, f"分析失败：{str(exc)[:200]}", event="failed")
    finally:
        _clear_cancel(task_id)
        db.close()
        release_algorithm_slot()


@router.get("/algorithms", response_model=AnalysisAlgorithmsResponse)
def list_analysis_algorithms(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    registry = AlgorithmRegistry(Path(settings.ALGORITHM_ROOT))
    algorithms = []
    for plugin in sorted(registry.plugins.values(), key=lambda item: (item.algorithm_type, item.algorithm_id)):
        algorithms.append({
            "algorithm_id": plugin.algorithm_id,
            "algorithm_name": plugin.algorithm_name,
            "algorithm_type": plugin.algorithm_type,
            "version": plugin.version,
            "entry": plugin.entry,
            "path": str(plugin.path),
            "params": plugin.params,
            "is_active": plugin.algorithm_id == registry.active_id(plugin.algorithm_type),
            "description": plugin.manifest.get("description"),
        })
    return {
        "active": {
            "sorting": registry.active_id("sorting"),
            "recognition": registry.active_id("recognition"),
        },
        "algorithms": algorithms,
    }


@router.post("/run", response_model=AnalysisRunStartedResponse, status_code=202)
def run_analysis(
    task_id: str,
    background_tasks: BackgroundTasks,
    data: AnalysisRunRequest = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _owner: User = Depends(require_task_owner()),
):
    task = db.query(Task).filter(Task.task_id == task_id).first()
    if not task:
        raise HTTPException(404, "分析任务不存在")
    if task.status in ("preprocessing", "analyzing"):
        raise HTTPException(409, "分析任务正在运行中")
    if task.status not in ("data_imported", "completed", "failed"):
        raise HTTPException(409, "请先导入数据后再运行分析")

    input_file = _active_analysis_input_file(task_id)
    if not input_file.exists():
        raise HTTPException(404, "未找到标准化数据文件，请重新导入数据")
    params = data.params if data and data.params else {}
    algorithm_ids = data.algorithm_ids if data and data.algorithm_ids else {}
    registry = AlgorithmRegistry(Path(settings.ALGORITHM_ROOT))
    from app.utils.algorithm_params import normalize_parameter_contracts, validate_parameter_values

    for algorithm_type, requested_id in (("sorting", algorithm_ids.get("sorting")), ("recognition", algorithm_ids.get("recognition"))):
        plugin = registry.resolve(algorithm_type, requested_id)
        merged_params = dict(plugin.params)
        merged_params.update((params or {}).get(algorithm_type) or {})
        try:
            validate_parameter_values(normalize_parameter_contracts(plugin.manifest), merged_params)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    if not try_acquire_algorithm_slot():
        raise HTTPException(503, "算法运行资源已满，请稍后重试")

    try:
        statuses = {key: "pending" for key in STEP_NAMES}
        analysis_state = _build_steps_state(statuses, "quality_check", 5)
        if not _claim_task_for_analysis(db, task_id, analysis_state):
            db.rollback()
            raise HTTPException(409, "分析任务正在运行中")
        db.commit()

        # 用 starlette 的线程池调度，避免同步阻塞占用事件循环
        from starlette.concurrency import run_in_threadpool
        background_tasks.add_task(run_in_threadpool, _execute_analysis_pipeline, task_id, params, algorithm_ids)
    except Exception:
        db.rollback()
        release_algorithm_slot()
        raise
    return {"task_id": task_id, "status": "preprocessing", "message": "分析已启动", "ws_channel": f"/ws/tasks/{task_id}"}


@router.get("/status", response_model=AnalysisStatusResponse)
def analysis_status(task_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user), _owner: User = Depends(require_task_owner())):
    task = db.query(Task).filter(Task.task_id == task_id).first()
    if not task:
        raise HTTPException(404, "分析任务不存在")
    payload = _read_steps(task)
    steps = []
    for step in payload.get("steps", []):
        steps.append({"name": step["name"], "status": step["status"], "duration_s": step.get("duration_s")})

    return AnalysisStatusResponse(
        task_id=task_id, status=task.status, current_step=payload.get("current_step"), percent=payload.get("percent", 0),
        steps=steps, started_at=payload.get("started_at"), elapsed_s=None,
    )


@router.get("/logs", response_model=AnalysisLogResponse)
def analysis_logs(task_id: str, tail: int = Query(100), db: Session = Depends(get_db), user: User = Depends(get_current_user), _owner: User = Depends(require_task_owner())):
    path = _task_log_path(task_id)
    if not path.exists():
        return AnalysisLogResponse(logs=[])
    lines = path.read_text(encoding="utf-8").splitlines()[-tail:]
    logs = []
    for line in lines:
        try:
            logs.append(json.loads(line))
        except json.JSONDecodeError:
            logs.append({"time": "", "level": "INFO", "message": line})
    return AnalysisLogResponse(logs=logs)


@router.post("/cancel", response_model=AnalysisCancelResponse)
def cancel_analysis(task_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user), _owner: User = Depends(require_task_owner())):
    task = db.query(Task).filter(Task.task_id == task_id).first()
    if not task:
        raise HTTPException(404, "分析任务不存在")
    if task.status not in ("preprocessing", "analyzing"):
        raise HTTPException(409, "当前状态无法中断")
    # 写取消标志文件，流水线主循环会在下一次轮询时 killpg 终止子进程。
    _request_cancel(task_id)
    _write_log(task_id, "INFO", "用户请求取消分析")
    return {"task_id": task_id, "status": "cancelled", "message": "取消请求已发送，正在终止算法子进程"}
