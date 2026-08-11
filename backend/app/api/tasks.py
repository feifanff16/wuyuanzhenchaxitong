"""分析任务 API。"""

import os
import shutil
from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session
from math import ceil

from app.core.database import get_db
from app.core.auth import get_current_user, require_task_owner
from app.models.user import User
from app.models.task import Task
from app.models.data_file import DataFile
from app.models.result import SortingResult, RecognitionResult
from app.models.emitter import EmitterInfo, EmitterActivity
from app.models.algorithm import AlgorithmRunRecord
from app.models.report import ReportRecord
from app.schemas.task import (
    TaskCreate, TaskUpdate, TaskListItem, TaskResponse, TaskBatchDeleteRequest, DataSummary,
    TaskSummaryResponse, TaskDeleteResponse, TaskBatchDeleteResponse,
)
from app.schemas.common import PaginatedResponse, PaginationInfo
from app.utils.id_gen import generate_task_id
from app.utils.storage import get_task_dir

router = APIRouter(prefix="/api/tasks", tags=["分析任务"])


def _has_standard_file(task_id: str) -> bool:
    return os.path.exists(os.path.join(get_task_dir(task_id), "standard", "standard_pdw.csv"))


def _task_list_item(task: Task, db: Session, summaries: dict[str, DataSummary] | None = None) -> TaskListItem:
    item = TaskListItem.model_validate(task)
    item.has_standard_file = _has_standard_file(task.task_id)
    if summaries is not None:
        item.data_summary = summaries.get(task.task_id, DataSummary(total_pulses=0, emitter_count=0, target_count=0))
    else:
        # Fallback for callers outside list_tasks. Avoid counting sorting_result here:
        # that table can contain millions of pulse rows and makes history pages time out.
        item.data_summary = DataSummary(
            total_pulses=db.query(func.coalesce(func.sum(DataFile.record_count), 0)).filter(DataFile.task_id == task.task_id).scalar() or 0,
            emitter_count=db.query(RecognitionResult).filter(RecognitionResult.task_id == task.task_id).count(),
            target_count=db.query(EmitterActivity).filter(EmitterActivity.task_id == task.task_id).count(),
        )
    return item


def _task_summaries(db: Session, task_ids: list[str]) -> dict[str, DataSummary]:
    """Build lightweight list summaries without scanning the large pulse result table."""
    summaries = {task_id: DataSummary(total_pulses=0, emitter_count=0, target_count=0) for task_id in task_ids}
    if not task_ids:
        return summaries

    for task_id, count in (
        db.query(DataFile.task_id, func.coalesce(func.sum(DataFile.record_count), 0))
        .filter(DataFile.task_id.in_(task_ids))
        .group_by(DataFile.task_id)
        .all()
    ):
        summaries[task_id].total_pulses = int(count or 0)

    for task_id, count in (
        db.query(RecognitionResult.task_id, func.count(RecognitionResult.result_id))
        .filter(RecognitionResult.task_id.in_(task_ids))
        .group_by(RecognitionResult.task_id)
        .all()
    ):
        summaries[task_id].emitter_count = int(count or 0)

    for task_id, count in (
        db.query(EmitterActivity.task_id, func.count(EmitterActivity.activity_id))
        .filter(EmitterActivity.task_id.in_(task_ids))
        .group_by(EmitterActivity.task_id)
        .all()
    ):
        summaries[task_id].target_count = int(count or 0)

    return summaries


def _task_response(task: Task) -> TaskResponse:
    item = TaskResponse.model_validate(task)
    item.has_standard_file = _has_standard_file(task.task_id)
    return item


def _ensure_can_delete(task: Task, user: User, db: Session | None = None) -> None:
    """管理员可以删除全部任务，普通用户只能删除自己创建的任务。"""
    if user.role != "admin" and task.created_by != user.user_id:
        raise HTTPException(status_code=403, detail="只能删除自己创建的分析任务")
    if task.status in {"preprocessing", "analyzing"}:
        # 进一步检查：是否真有算法在跑。BackgroundTasks 进程崩溃/服务重启后
        # 可能让状态卡死在 analyzing，但实际已无活跃进程——这种僵尸状态允许删除。
        if db is not None and _has_running_algorithm(db, task.task_id):
            raise HTTPException(status_code=409, detail="任务正在分析中，请先中断分析再删除")
        # 没有活跃算法记录 → 是僵尸状态，允许删除（避免用户被卡死无法清理）


def _has_running_algorithm(db: Session, task_id: str) -> bool:
    """该任务是否真有算法在跑（status='running' 的运行记录）。"""
    running = db.query(AlgorithmRunRecord).filter(
        AlgorithmRunRecord.task_id == task_id,
        AlgorithmRunRecord.status == "running",
    ).count()
    return running > 0


def _delete_task_records(db: Session, task: Task) -> dict[str, int]:
    """清理任务及一键分析产生的所有关联数据；由调用方统一提交事务。"""
    task_id = task.task_id
    target_ids = {
        row[0]
        for row in db.query(EmitterActivity.emitter_id)
        .filter(EmitterActivity.task_id == task_id)
        .all()
    }
    target_ids.update(
        row[0]
        for row in db.query(RecognitionResult.matched_target_id)
        .filter(
            RecognitionResult.task_id == task_id,
            RecognitionResult.matched_target_id.isnot(None),
        )
        .all()
    )

    counts = {
        "sorting_results": db.query(SortingResult).filter(SortingResult.task_id == task_id).delete(synchronize_session=False),
        "recognition_results": db.query(RecognitionResult).filter(RecognitionResult.task_id == task_id).delete(synchronize_session=False),
        "target_activities": db.query(EmitterActivity).filter(EmitterActivity.task_id == task_id).delete(synchronize_session=False),
        "algorithm_runs": db.query(AlgorithmRunRecord).filter(AlgorithmRunRecord.task_id == task_id).delete(synchronize_session=False),
        "data_files": db.query(DataFile).filter(DataFile.task_id == task_id).delete(synchronize_session=False),
        "reports": db.query(ReportRecord).filter(ReportRecord.task_id == task_id).delete(synchronize_session=False),
        "targets": 0,
    }

    # 仅删除本任务自动生成且已无其他任务活动记录的目标，避免误删共享/人工目标。
    # 批量查询消除 N+1：一次取所有 emitter + 每个的剩余 activity 计数
    if target_ids:
        emitters = {
            e.emitter_id: e
            for e in db.query(EmitterInfo).filter(EmitterInfo.emitter_id.in_(target_ids)).all()
        }
        # 批量统计每个 emitter 的剩余 activity 数量和时间范围
        from sqlalchemy import func
        remaining_stats = {
            row[0]: {"count": int(row[1] or 0), "min_time": row[2], "max_time": row[3]}
            for row in db.query(
                EmitterActivity.emitter_id,
                func.count(EmitterActivity.activity_id),
                func.min(EmitterActivity.appear_time),
                func.max(EmitterActivity.appear_time),
            )
            .filter(EmitterActivity.emitter_id.in_(target_ids))
            .group_by(EmitterActivity.emitter_id)
            .all()
        }
        safe_task_id = "".join(ch if ch.isalnum() else "_" for ch in task_id)
        for emitter_id in target_ids:
            emitter = emitters.get(emitter_id)
            if not emitter:
                continue
            stats = remaining_stats.get(emitter_id, {"count": 0, "min_time": None, "max_time": None})
            if stats["count"] > 0:
                emitter.appear_count = stats["count"]
                if stats["min_time"]:
                    emitter.first_seen_at = stats["min_time"]
                    emitter.last_seen_at = stats["max_time"]
            else:
                is_auto_target = emitter.emitter_id.startswith(f"EM_{safe_task_id}_")
                if not is_auto_target and emitter.description != f"由任务 {task_id} 的一键分析结果自动更新":
                    continue
                db.delete(emitter)
                counts["targets"] += 1

    db.delete(task)
    return counts


def _remove_task_directory(task_id: str) -> None:
    task_dir = get_task_dir(task_id)
    if os.path.exists(task_dir):
        shutil.rmtree(task_dir, ignore_errors=True)


@router.post("", response_model=TaskResponse, status_code=201)
def create_task(data: TaskCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    task_id = generate_task_id()
    task_name = data.task_name or f"无源侦察分析_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')}"
    task = Task(
        task_id=task_id,
        task_name=task_name,
        task_time=data.task_time or datetime.now(timezone.utc),
        data_source=data.data_source,
        task_area=data.task_area,
        description=data.description,
        status="created",
        created_by=user.user_id,
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return TaskResponse.model_validate(task)


@router.get("", response_model=PaginatedResponse[TaskListItem])
def list_tasks(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status_filter: Optional[str] = Query(None, alias="status"),
    keyword: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    q = db.query(Task)
    if user.role != "admin":
        q = q.filter(Task.created_by == user.user_id)
    if status_filter:
        q = q.filter(Task.status == status_filter)
    if keyword:
        q = q.filter(Task.task_name.ilike(f"%{keyword}%"))
    q = q.order_by(Task.task_time.is_(None), Task.task_time.desc(), Task.created_at.desc())

    total = q.count()
    items = q.offset((page - 1) * page_size).limit(page_size).all()
    summaries = _task_summaries(db, [t.task_id for t in items])

    return PaginatedResponse(
        data=[_task_list_item(t, db, summaries) for t in items],
        pagination=PaginationInfo(page=page, page_size=page_size, total=total, total_pages=max(1, ceil(total / page_size))),
    )


@router.get("/summary", response_model=TaskSummaryResponse)
def task_summary(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """返回全局任务计数（不受分页限制）。"""
    total = db.query(Task).count()
    completed = db.query(Task).filter(Task.status == "completed").count()
    analyzing = db.query(Task).filter(Task.status.in_(["preprocessing", "analyzing"])).count()
    failed = db.query(Task).filter(Task.status == "failed").count()
    return {
        "total": total,
        "completed": completed,
        "analyzing": analyzing,
        "failed": failed,
    }


@router.get("/{task_id}", response_model=TaskResponse)
def get_task(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _owner: User = Depends(require_task_owner()),
):
    task = db.query(Task).filter(Task.task_id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="分析任务不存在")
    return _task_response(task)


@router.put("/{task_id}", response_model=TaskResponse)
def update_task(
    task_id: str,
    data: TaskUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _owner: User = Depends(require_task_owner()),
):
    task = db.query(Task).filter(Task.task_id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="分析任务不存在")
    update_data = data.model_dump(exclude_unset=True, exclude={"archived"})
    for key, val in update_data.items():
        setattr(task, key, val)
    if data.archived is True:
        task.archived_at = datetime.now(timezone.utc)
        task.status = "archived"
    db.commit()
    db.refresh(task)
    return _task_response(task)


@router.post("/batch-delete", response_model=TaskBatchDeleteResponse)
def batch_delete_tasks(data: TaskBatchDeleteRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task_ids = list(dict.fromkeys(data.task_ids))
    tasks = db.query(Task).filter(Task.task_id.in_(task_ids)).all()
    task_map = {task.task_id: task for task in tasks}
    missing_ids = [task_id for task_id in task_ids if task_id not in task_map]
    if missing_ids:
        raise HTTPException(status_code=404, detail=f"分析任务不存在：{', '.join(missing_ids)}")

    for task in tasks:
        _ensure_can_delete(task, user, db)

    totals: dict[str, int] = {
        "sorting_results": 0, "recognition_results": 0, "target_activities": 0,
        "algorithm_runs": 0, "data_files": 0, "reports": 0, "targets": 0,
    }
    for task_id in task_ids:
        counts = _delete_task_records(db, task_map[task_id])
        for key, count in counts.items():
            totals[key] += count
    db.commit()
    for task_id in task_ids:
        _remove_task_directory(task_id)
    return {"message": "已批量删除", "deleted_count": len(task_ids), "deleted": totals}


@router.delete("/{task_id}", response_model=TaskDeleteResponse)
def delete_task(task_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = db.query(Task).filter(Task.task_id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="分析任务不存在")
    _ensure_can_delete(task, user, db)
    counts = _delete_task_records(db, task)
    db.commit()
    _remove_task_directory(task_id)
    return {"message": "已删除", "task_id": task_id, "deleted": counts}
