"""认证依赖 — JWT 验证与 RBAC 权限控制。

Token 来源优先级：
  1. Authorization: Bearer <token> 头 — 每个浏览器标签页 sessionStorage 独立携带
  2. httpOnly Cookie（access_token）— 兼容未升级客户端

带 X-Auth-Tab 的请求表示前端已启用“标签页独立登录态”。此时如果没有
Authorization 头，不再回退共享 Cookie，避免同一浏览器多用户串号。
"""

from typing import Optional
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import decode_token
from app.models.log import OperationLog
from app.models.user import User

security = HTTPBearer(auto_error=False)


def _extract_token_from_request(request: Request) -> Optional[str]:
    """从请求中提取 access token（优先 Authorization，其次 Cookie）。"""
    # 1) Authorization: Bearer <token>
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:]
    # 2) 新前端标签页模式：没有当前标签页 token 时不要回退共享 Cookie
    if request.headers.get("X-Auth-Tab"):
        return None
    # 3) httpOnly Cookie（兼容旧客户端）
    token = request.cookies.get("access_token")
    if token:
        return token
    # 3) HTTPBearer dependency (also from Authorization header)
    return None


def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    db: Session = Depends(get_db),
) -> User:
    # 单请求内缓存：避免同一请求中 get_current_user 被 Depends 多次调用时重复查 DB
    cached = getattr(request.state, "_cached_user", None)
    if cached is not None:
        return cached
    token = _extract_token_from_request(request)
    if not token and credentials:
        token = credentials.credentials

    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="未提供认证令牌")

    payload = decode_token(token)
    if not payload or payload.get("type") != "access":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="令牌无效或已过期")

    user = db.query(User).filter(User.user_id == payload["sub"]).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户不存在或已禁用")
    # token_version 不符：说明改密/重置/被禁后此 token 已失效
    payload_tv = payload.get("tv", 0)
    if int(payload_tv) != int(user.token_version or 0):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="登录态已失效，请重新登录")
    request.state._cached_user = user
    return user


def require_role(*roles: str):
    """RBAC 权限装饰器工厂。"""

    async def role_checker(
        request: Request,
        db: Session = Depends(get_db),
        user: User = Depends(get_current_user),
    ):
        if user.role not in roles:
            db.add(OperationLog(
                user_id=user.user_id,
                action="access_denied",
                target_type="route",
                target_id=request.url.path[:64],
                detail=f"用户 {user.username} 访问受限接口被拒绝",
                ip_address=request.client.host if request.client else "",
                result="failed",
                error_message="权限不足",
            ))
            db.commit()
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="权限不足")
        return user

    return role_checker


# ── 预置角色依赖 ──
require_admin = require_role("admin")


def require_task_owner(task_id_param: str = "task_id"):
    """校验当前用户是任务的创建者或管理员（需搭配 get_current_user）。

    用法：
        @router.delete("/tasks/{task_id}")
        def delete_task(
            task_id: str,
            user: User = Depends(get_current_user),
            _owner: User = Depends(require_task_owner()),
            db: Session = Depends(get_db),
        ):
            ...
    """
    from app.models.task import Task

    def owner_checker(
        request: Request,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> User:
        # 缓存 user 到 request.state，避免同请求中 get_current_user 被重复调用
        if not hasattr(request.state, "_cached_user"):
            request.state._cached_user = user
        task_id = request.path_params.get(task_id_param)
        if not task_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="缺少任务 ID")
        task = db.query(Task).filter(Task.task_id == task_id).first()
        if not task:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在")
        if user.role != "admin" and task.created_by != user.user_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权访问此任务")
        return user

    return owner_checker
