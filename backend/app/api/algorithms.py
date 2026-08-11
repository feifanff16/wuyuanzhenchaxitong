"""普通用户（含学校账号）修改算法参数的入口。

权限规则：
- admin 走 /api/admin/algorithms/{id}/params（保留原端点，可改任意算法）
- 普通用户走本文件 /api/algorithms/{id}/params：
  - 仅当 algorithm_id 属于该用户所在学校时允许；否则 403
  - 业务逻辑（参数校验、写文件、写 DB）复用 algorithm_params_service

这样既保留 admin 的全权语义，又让学校用户能改自己的算法。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api.admin import _sync_algorithms_from_manifests
from app.core.auth import get_current_user
from app.core.database import get_db
from app.models.algorithm import AlgorithmInfo
from app.models.log import OperationLog
from app.models.user import User
from app.schemas.algorithm import AlgorithmListResponse, AlgorithmMutationResponse, AlgorithmParamsUpdateRequest
from app.services.algorithm_params_service import (
    algorithm_item,
    apply_algorithm_params_update,
    audit_json,
)
from app.utils.school_algorithms import can_manage_algorithm

router = APIRouter(prefix="/api/algorithms", tags=["算法参数"])

# ── 内存缓存：避免每次 GET 都做磁盘扫描 + DB 同步 ──────────────
# 三个验证页面 onMounted 都会调用 /api/algorithms，而后端
# _sync_algorithms_from_manifests 每次都会遍历所有 manifest.json +
# 逐条 upsert + commit。缓存 5 秒即可消除连续点击的重复开销。
_ALGO_CACHE_TTL_SECONDS = 5
_algo_list_cache: list[dict] | None = None
_algo_cache_at: float = 0.0
_algo_cache_scope: tuple[str, ...] | None = None


def _invalidate_algo_cache() -> None:
    global _algo_list_cache, _algo_cache_at, _algo_cache_scope
    _algo_list_cache = None
    _algo_cache_at = 0.0
    _algo_cache_scope = None


@router.get("", response_model=AlgorithmListResponse)
@router.get("/", response_model=AlgorithmListResponse)
def list_algorithms_for_current_user(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """列出当前用户能管理的算法（普通用户只看本学校；admin 看全部）。"""
    global _algo_list_cache, _algo_cache_at, _algo_cache_scope

    from app.utils.school_algorithms import algorithms_for_user

    allowed = algorithms_for_user(user)  # None=全部（admin）；list=限定清单
    cache_scope = None if allowed is None else tuple(sorted(allowed))
    now = time.monotonic()
    if (
        _algo_list_cache is not None
        and _algo_cache_scope == cache_scope
        and (now - _algo_cache_at) < _ALGO_CACHE_TTL_SECONDS
    ):
        return {"algorithms": _algo_list_cache}

    synced = _sync_algorithms_from_manifests(db)
    discovered_ids = [algorithm.algorithm_id for algorithm in synced]
    if not discovered_ids:
        return {"algorithms": []}
    q = db.query(AlgorithmInfo).filter(AlgorithmInfo.algorithm_id.in_(discovered_ids))
    if allowed is not None:
        if not allowed:
            return {"algorithms": []}
        q = q.filter(AlgorithmInfo.algorithm_id.in_(allowed))
    items = q.order_by(AlgorithmInfo.algorithm_type, AlgorithmInfo.algorithm_id).all()
    result = {"algorithms": [algorithm_item(a) for a in items]}

    _algo_list_cache = result["algorithms"]
    _algo_cache_at = now
    _algo_cache_scope = cache_scope
    return result


@router.put("/{algorithm_id}/params", response_model=AlgorithmMutationResponse)
def update_my_algorithm_params(
    algorithm_id: str,
    data: AlgorithmParamsUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """修改算法参数（学校用户限本学校算法，admin 任意）。"""
    _sync_algorithms_from_manifests(db)

    # 学校归属鉴权：非 admin 且 algorithm_id 不属于本学校 → 403
    if not can_manage_algorithm(user, algorithm_id):
        # 写一条 access_denied 审计日志便于追溯
        db.add(OperationLog(
            user_id=user.user_id,
            action="update_algorithm_params_denied",
            target_type="algorithm",
            target_id=algorithm_id,
            detail=f"用户 {user.username}（school={user.school}）尝试修改非本学校算法 {algorithm_id}",
            ip_address=request.client.host if request.client else "",
            result="failed",
            error_message="权限不足：仅可修改本学校算法",
        ))
        db.commit()
        raise HTTPException(403, "权限不足：仅可修改本学校算法")

    # 复用业务逻辑
    algo, before_params, updated_params = apply_algorithm_params_update(
        db, algorithm_id, data.params,
    )

    # 普通用户操作也要写审计日志（OperationLog）
    db.add(OperationLog(
        user_id=user.user_id,
        action="update_algorithm_params",
        target_type="algorithm",
        target_id=algorithm_id,
        detail=f"用户 {user.username} 修改算法 {algo.algorithm_name} 参数",
        ip_address=request.client.host if request.client else "",
        before_value=audit_json(before_params),
        after_value=audit_json(updated_params),
    ))
    db.commit()
    # 参数变更后失效算法列表缓存，确保下次列表请求拿到最新值
    _invalidate_algo_cache()
    return {"message": "algorithm params saved", "algorithm": algorithm_item(algo)}
