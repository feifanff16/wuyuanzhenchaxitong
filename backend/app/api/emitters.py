"""辐射源/目标库 API。"""

from math import ceil
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.auth import get_current_user
from app.models.user import User
from app.models.emitter import EmitterInfo, EmitterActivity
from app.models.result import RecognitionResult
from app.schemas.emitter import EmitterCreate, EmitterUpdate, EmitterResponse, EmitterDetailResponse, EmitterDeleteResponse
from app.schemas.common import PaginatedResponse, PaginationInfo

router = APIRouter(prefix="/api/emitters", tags=["目标库"])


def _can_manage_emitter(user: User, emitter: EmitterInfo) -> bool:
    """当前用户是否能编辑/删除此目标。

    - admin：全部可管
    - 普通用户：仅自己创建的（emitter.created_by == user.user_id）可管
    - 历史目标（created_by 为 NULL，视为系统创建）：仅 admin 可管
    """
    if user.role == "admin":
        return True
    return bool(emitter.created_by) and emitter.created_by == user.user_id


def _attach_can_manage(emitter: EmitterInfo, user: User) -> EmitterResponse:
    """构造 EmitterResponse 并填充 can_manage 字段（schema 层默认 False）。"""
    resp = EmitterResponse.model_validate(emitter)
    resp.can_manage = _can_manage_emitter(user, emitter)
    return resp


@router.get("", response_model=PaginatedResponse[EmitterResponse])
def list_emitters(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    keyword: Optional[str] = None,
    emitter_type: Optional[str] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    q = db.query(EmitterInfo)
    if keyword:
        q = q.filter(EmitterInfo.emitter_name.ilike(f"%{keyword}%"))
    if emitter_type:
        q = q.filter(EmitterInfo.emitter_type == emitter_type)
    q = q.order_by(EmitterInfo.last_seen_at.desc().nulls_last())

    total = q.count()
    items = q.offset((page - 1) * page_size).limit(page_size).all()
    return PaginatedResponse(
        # 列表里同样填 can_manage，前端按行控制编辑/删除按钮显隐
        data=[_attach_can_manage(e, user) for e in items],
        pagination=PaginationInfo(page=page, page_size=page_size, total=total, total_pages=max(1, ceil(total / page_size))),
    )


@router.post("", response_model=EmitterResponse, status_code=201)
def create_emitter(data: EmitterCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """创建目标。任何登录用户都能创建；created_by 记录创建者。"""
    emitter = EmitterInfo(**data.model_dump())
    emitter.created_by = user.user_id
    db.add(emitter)
    db.commit()
    db.refresh(emitter)
    return _attach_can_manage(emitter, user)


@router.get("/{emitter_id}", response_model=EmitterDetailResponse)
def get_emitter(emitter_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    emitter = db.query(EmitterInfo).filter(EmitterInfo.emitter_id == emitter_id).first()
    if not emitter:
        raise HTTPException(404, "目标不存在")
    activities = db.query(EmitterActivity).filter(EmitterActivity.emitter_id == emitter_id).order_by(EmitterActivity.appear_time.desc()).limit(20).all()
    result = EmitterDetailResponse.model_validate(emitter)
    result.activity_history = [{"task_id": a.task_id, "appear_time": str(a.appear_time)} for a in activities]
    result.can_manage = _can_manage_emitter(user, emitter)
    return result


@router.put("/{emitter_id}", response_model=EmitterResponse)
def update_emitter(emitter_id: str, data: EmitterUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """修改目标。仅创建者或管理员；其他人 403。"""
    emitter = db.query(EmitterInfo).filter(EmitterInfo.emitter_id == emitter_id).first()
    if not emitter:
        raise HTTPException(404, "目标不存在")
    if not _can_manage_emitter(user, emitter):
        raise HTTPException(403, "无权修改此目标：仅创建者或管理员可改")
    for key, val in data.model_dump(exclude_unset=True).items():
        setattr(emitter, key, val)
    db.commit()
    db.refresh(emitter)
    return _attach_can_manage(emitter, user)


@router.delete("/{emitter_id}", response_model=EmitterDeleteResponse)
def delete_emitter(emitter_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """删除目标。仅创建者或管理员；其他人 403。"""
    emitter = db.query(EmitterInfo).filter(EmitterInfo.emitter_id == emitter_id).first()
    if not emitter:
        raise HTTPException(404, "目标不存在")
    if not _can_manage_emitter(user, emitter):
        raise HTTPException(403, "无权删除此目标：仅创建者或管理员可删")
    activity_count = db.query(EmitterActivity).filter(EmitterActivity.emitter_id == emitter_id).delete(synchronize_session=False)
    db.query(RecognitionResult).filter(RecognitionResult.matched_target_id == emitter_id).update(
        {RecognitionResult.matched_target_id: None}, synchronize_session=False,
    )
    db.delete(emitter)
    db.commit()
    return {"message": "已删除", "emitter_id": emitter_id, "deleted_activities": activity_count}
