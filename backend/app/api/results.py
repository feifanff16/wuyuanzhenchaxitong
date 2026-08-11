"""结果查询 API。"""

import csv
import ast
from datetime import datetime, timezone
from math import ceil
from pathlib import Path
from typing import Optional, Any
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.auth import get_current_user, require_task_owner
from app.core.config import settings
from app.models.user import User
from app.models.task import Task
from app.models.algorithm import AlgorithmRunRecord
from app.models.result import SortingResult, RecognitionResult
from app.schemas.result import (
    SortingResultItem, RecognitionResultItem, TargetMatchItem,
    ConfirmRequest, BatchConfirmRequest, RemarkUpdate,
    TargetMatchesResponse, ResultConfirmResponse, BatchConfirmResponse, RemarkResponse,
)
from app.schemas.common import PaginatedResponse, PaginationInfo

router = APIRouter(prefix="/api", tags=["结果"])


def _ensure_result_ownership(db: Session, user: User, result_id: str) -> None:
    """验证结果记录的所属任务归当前用户所有（或用户是管理员）。"""
    if user.role == "admin":
        return
    for model in [SortingResult, RecognitionResult]:
        r = db.query(model).filter(model.result_id == result_id).first()
        if r:
            task = db.query(Task).filter(Task.task_id == r.task_id).first()
            if not task or task.created_by != user.user_id:
                raise HTTPException(status.HTTP_403_FORBIDDEN, "无权操作此结果")
            return
    raise HTTPException(404, "结果不存在")


def _ensure_batch_result_ownership(db: Session, user: User, result_ids: list[str]) -> None:
    """批量验证结果归属。管理员跳过，否则任一不属于则拒绝。"""
    if user.role == "admin":
        return
    # 收集所有涉及的 task_id
    task_ids: set[str] = set()
    for model in [SortingResult, RecognitionResult]:
        rows = db.query(model.task_id).filter(model.result_id.in_(result_ids)).all()
        for row in rows:
            task_ids.add(row.task_id)
    # 验证每个 task 的所有权
    tasks = db.query(Task).filter(Task.task_id.in_(task_ids)).all()
    task_map = {t.task_id: t for t in tasks}
    for tid in task_ids:
        task = task_map.get(tid)
        if not task or task.created_by != user.user_id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"无权操作结果（任务 {tid}）")


CHENGDIAN2_RADAR_NAMES = [
    "DZKD-地基1",
    "DZKD-地基2",
    "DZKD-地基3",
    "DZKD-舰载1",
    "DZKD-舰载2",
    "DZKD-舰载3",
    "DZKD-舰载4",
    "DZKD-舰载5",
    "DZKD-舰载6",
    "DZKD-机载1",
    "DZKD-机载2",
    "DZKD-机载3",
    "DZKD-机载4",
    "DZKD-机载5",
    "DZKD-机载6",
    "DZKD-机载7",
    "DZKD-地基4",
    "DZKD-地基5",
    "DZKD-地基6",
]


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"nan", "none", "null"} else text


def _as_int(value: Any, default: int = 0) -> int:
    text = _clean_text(value)
    if not text:
        return default
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    text = _clean_text(value)
    if not text:
        return default
    try:
        return float(text)
    except (TypeError, ValueError):
        return default


def _as_int_list(value: Any) -> list[int]:
    if value is None:
        return []
    if isinstance(value, list):
        return [_as_int(item, default=-1) for item in value if _as_int(item, default=-1) >= 0]
    text = _clean_text(value)
    if not text:
        return []
    try:
        parsed = ast.literal_eval(text)
        if isinstance(parsed, list):
            return [_as_int(item, default=-1) for item in parsed if _as_int(item, default=-1) >= 0]
    except (ValueError, SyntaxError):
        pass
    digits = [part for part in text.replace("[", "").replace("]", "").replace("(", "").replace(")", "").split(",")]
    return [_as_int(part, default=-1) for part in digits if _as_int(part, default=-1) >= 0]


def _latest_run(db: Session, task_id: str, algorithm_type: str) -> AlgorithmRunRecord | None:
    return (
        db.query(AlgorithmRunRecord)
        .filter(
            AlgorithmRunRecord.task_id == task_id,
            AlgorithmRunRecord.algorithm_type == algorithm_type,
            AlgorithmRunRecord.output_file_path.isnot(None),
        )
        .order_by(AlgorithmRunRecord.end_time.desc(), AlgorithmRunRecord.created_at.desc())
        .first()
    )


def _read_group_mapping(group_path: Path) -> dict[str, list[int]]:
    mapping: dict[str, list[int]] = {}
    if not group_path.exists():
        return mapping
    with group_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        for row in reader:
            radar_type = _clean_text(row.get("type"))
            if not radar_type:
                continue
            group_id = _as_int(row.get("group_id"), default=-1)
            if group_id < 0:
                continue
            mapping.setdefault(radar_type, []).append(group_id)
    for group_ids in mapping.values():
        group_ids[:] = sorted(set(group_ids))
    return mapping


def _read_recognition_summary(output_path: Path) -> list[dict[str, Any]]:
    if not output_path.exists():
        return []
    group_map = _read_group_mapping(output_path.with_name("chengdian2_group_recognition.csv"))
    rows: list[dict[str, Any]] = []
    with output_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        for row in reader:
            radar_type = _clean_text(row.get("radar_type")) or _clean_text(row.get("emitter_cluster_id")) or _clean_text(row.get("type"))
            matched_group_ids = _as_int_list(row.get("matched_group_ids"))
            if not matched_group_ids:
                matched_group_ids = group_map.get(radar_type, [])
            rows.append({
                "emitter_cluster_id": _clean_text(row.get("emitter_cluster_id")) or radar_type,
                "emitter_type": _clean_text(row.get("emitter_type")),
                "radar_type": radar_type,
                "work_mode": _clean_text(row.get("work_mode")),
                "frequency_range_MHz": _clean_text(row.get("frequency_range_MHz")),
                "pw_range_us": _clean_text(row.get("pw_range_us")),
                "pri_feature": _clean_text(row.get("pri_feature")),
                "doa_range_deg": _clean_text(row.get("doa_range_deg")),
                "confidence": _as_float(row.get("confidence")),
                "matched_target_id": _clean_text(row.get("matched_target_id")) or None,
                "presence": _clean_text(row.get("presence")) or "无",
                "group_count": _as_int(row.get("group_count")),
                "pulse_count": _as_int(row.get("pulse_count")),
                "pulse_ratio": _as_float(row.get("pulse_ratio")),
                "matched_group_ids": matched_group_ids,
            })
    return rows


def _project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _range_text(values: list[float], precision: int) -> str:
    clean = [value for value in values if isinstance(value, (int, float))]
    if not clean:
        return ""
    return f"{min(clean):.{precision}f},{max(clean):.{precision}f}"


def _read_direct_infer_summary(infer_path: Path) -> list[dict[str, Any]]:
    if not infer_path.exists():
        return []

    rows_by_type: dict[str, list[dict[str, Any]]] = {}
    with infer_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        fieldnames = reader.fieldnames or []
        cluster_field = next((name for name in ["dzkdgl ID", "emitter_cluster_id", "group_id", "cluster_id", "label"] if name in fieldnames), None)
        for row in reader:
            radar_type = _clean_text(row.get("type"))
            if not radar_type:
                continue
            row["_cluster_id"] = row.get(cluster_field) if cluster_field else ""
            rows_by_type.setdefault(radar_type, []).append(row)

    total_rows = max(sum(len(rows) for rows in rows_by_type.values()), 1)
    output_rows: list[dict[str, Any]] = []
    for radar_type in CHENGDIAN2_RADAR_NAMES:
        rows = rows_by_type.get(radar_type, [])
        if not rows:
            output_rows.append({
                "emitter_cluster_id": radar_type,
                "emitter_type": "无",
                "radar_type": radar_type,
                "work_mode": "absent_source",
                "frequency_range_MHz": "",
                "pw_range_us": "",
                "pri_feature": "簇数:0; 脉冲数:0",
                "doa_range_deg": "",
                "confidence": 0.0,
                "matched_target_id": radar_type,
                "presence": "无",
                "group_count": 0,
                "pulse_count": 0,
                "pulse_ratio": 0.0,
                "matched_group_ids": [],
            })
            continue

        group_ids = sorted(set(_as_int(row.get("_cluster_id"), default=-1) for row in rows if _as_int(row.get("_cluster_id"), default=-1) >= 0))
        # 置信度按簇平均后再对型号平均，避免大簇把小簇权重完全淹没。
        cluster_confidences: list[float] = []
        for group_id in group_ids:
            confidences = [_as_float(row.get("confidence")) for row in rows if _as_int(row.get("_cluster_id"), default=-1) == group_id]
            confidences = [value for value in confidences if value > 0]
            if confidences:
                cluster_confidences.append(sum(confidences) / len(confidences))
        if not cluster_confidences:
            confidences = [_as_float(row.get("confidence")) for row in rows]
            cluster_confidences = [value for value in confidences if value > 0]

        output_rows.append({
            "emitter_cluster_id": radar_type,
            "emitter_type": "有",
            "radar_type": radar_type,
            "work_mode": "detected_source",
            "frequency_range_MHz": _range_text([_as_float(row.get("CF")) for row in rows], 2),
            "pw_range_us": _range_text([_as_float(row.get("PW")) for row in rows], 3),
            "pri_feature": f"簇数:{len(group_ids)}; 脉冲数:{len(rows)}",
            "doa_range_deg": _range_text([_as_float(row.get("DOA")) for row in rows], 2),
            "confidence": sum(cluster_confidences) / len(cluster_confidences) if cluster_confidences else 0.0,
            "matched_target_id": radar_type,
            "presence": "有",
            "group_count": len(group_ids),
            "pulse_count": len(rows),
            "pulse_ratio": float(len(rows) / total_rows),
            "matched_group_ids": group_ids,
        })

    return output_rows


def _write_derived_summary(rows: list[dict[str, Any]]) -> Path | None:
    if not rows:
        return None
    output_dir = Path(settings.STORAGE_ROOT) / "derived_results"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "chengdian2_direct_recognition_summary.csv"
    fields = [
        "emitter_cluster_id",
        "emitter_type",
        "radar_type",
        "work_mode",
        "frequency_range_MHz",
        "pw_range_us",
        "pri_feature",
        "doa_range_deg",
        "confidence",
        "matched_target_id",
        "presence",
        "group_count",
        "pulse_count",
        "pulse_ratio",
        "matched_group_ids",
    ]
    with output_path.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fields})
    return output_path


def _direct_chengdian2_summary() -> list[dict[str, Any]]:
    infer_path = Path(settings.ALGORITHM_ROOT) / "chengdian2_identify" / "infer_result.csv"
    rows = _read_direct_infer_summary(infer_path)
    _write_derived_summary(rows)
    return rows


def _recognition_summary_from_run(db: Session, task_id: str) -> tuple[AlgorithmRunRecord | None, list[dict[str, Any]]]:
    run = _latest_run(db, task_id, "recognition")
    if not run or not run.output_file_path:
        return run, _direct_chengdian2_summary()
    output_path = Path(run.output_file_path)
    if not output_path.exists():
        return run, _direct_chengdian2_summary()
    rows = _read_recognition_summary(output_path)
    return run, rows or _direct_chengdian2_summary()


@router.get("/tasks/{task_id}/sorting-results", response_model=PaginatedResponse[SortingResultItem])
def list_sorting_results(
    task_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=1000),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _owner: User = Depends(require_task_owner()),
):
    latest_run = _latest_run(db, task_id, "sorting")
    q = db.query(SortingResult).filter(SortingResult.task_id == task_id)
    if latest_run:
        q = q.filter(SortingResult.run_id == latest_run.run_id)
    total = q.count()
    items = q.offset((page - 1) * page_size).limit(page_size).all()
    return PaginatedResponse(
        data=[SortingResultItem.model_validate(r) for r in items],
        pagination=PaginationInfo(page=page, page_size=page_size, total=total, total_pages=max(1, ceil(total / page_size))),
    )


@router.get("/tasks/{task_id}/recognition-results", response_model=PaginatedResponse[RecognitionResultItem])
def list_recognition_results(
    task_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _owner: User = Depends(require_task_owner()),
):
    latest_run = _latest_run(db, task_id, "recognition")
    q = db.query(RecognitionResult).filter(RecognitionResult.task_id == task_id)
    if latest_run:
        q = q.filter(RecognitionResult.run_id == latest_run.run_id)
    total = q.count()
    records = q.offset((page - 1) * page_size).limit(page_size).all()
    items = [RecognitionResultItem.model_validate(record) for record in records]
    return PaginatedResponse(
        data=items,
        pagination=PaginationInfo(page=page, page_size=page_size, total=total, total_pages=max(1, ceil(total / page_size))),
    )


@router.get("/tasks/{task_id}/target-matches", response_model=TargetMatchesResponse)
def target_matches(task_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user), _owner: User = Depends(require_task_owner())):
    # 由结果分析服务提供
    return {"matches": []}


@router.post("/results/{result_id}/confirm", response_model=ResultConfirmResponse)
def confirm_result(result_id: str, data: ConfirmRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _ensure_result_ownership(db, user, result_id)
    for model in [SortingResult, RecognitionResult]:
        r = db.query(model).filter(model.result_id == result_id).first()
        if r:
            r.is_confirmed = data.confirmed
            r.confirmed_by = user.user_id if data.confirmed else None
            db.commit()
            return {"message": "确认成功"}
    raise HTTPException(404, "结果不存在")


@router.post("/results/batch-confirm", response_model=BatchConfirmResponse)
def batch_confirm(data: BatchConfirmRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _ensure_batch_result_ownership(db, user, data.result_ids)
    total_confirmed = 0
    for model in [SortingResult, RecognitionResult]:
        updated = db.query(model).filter(model.result_id.in_(data.result_ids)).update(
            {model.is_confirmed: data.confirmed, model.confirmed_by: user.user_id if data.confirmed else None},
            synchronize_session=False,
        )
        total_confirmed += updated
    if total_confirmed:
        db.commit()
        return {"confirmed_count": total_confirmed, "failed_ids": []}
    raise HTTPException(404, "未找到任何结果")


@router.put("/results/{result_id}/remark", response_model=RemarkResponse)
def update_remark(result_id: str, data: RemarkUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """更新结果备注。真正落库到 SortingResult / RecognitionResult 的 remark 字段。"""
    _ensure_result_ownership(db, user, result_id)
    for model in [SortingResult, RecognitionResult]:
        r = db.query(model).filter(model.result_id == result_id).first()
        if r:
            r.remark = data.remark
            db.commit()
            return {"message": "备注已更新", "result_id": result_id, "remark": data.remark}
    raise HTTPException(404, "结果不存在")
