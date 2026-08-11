"""WebSocket 推送 — 任务进度实时通知。

浏览器升级请求优先使用 httpOnly Cookie 中的 access token，也兼容
``?token=`` 参数。订阅权限以数据库中的用户状态和任务所有权为准。
"""

from __future__ import annotations

import asyncio
import threading
from typing import Optional

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect, status

from app.core.database import SessionLocal
from app.core.security import decode_token
from app.models.task import Task
from app.models.user import User


router = APIRouter(tags=["WebSocket"])

Connection = tuple[WebSocket, asyncio.AbstractEventLoop]
_active_lock = threading.Lock()
_active_connections: dict[str, set[Connection]] = {}


def _verify_token(token: Optional[str]) -> tuple[Optional[str], int]:
    """校验 access token，返回 (user_id, token_version)；失败返回 (None, 0)。"""
    if not token:
        return None, 0
    payload = decode_token(token)
    if not payload or payload.get("type") != "access":
        return None, 0
    return payload.get("sub"), int(payload.get("tv", 0))


def _authorize_task_subscription(user_id: str, task_id: str, token_version: int = 0) -> bool:
    """仅允许有效用户订阅本人任务，管理员可订阅全部任务。

    同时校验 token_version 与当前 DB 中的版本一致，避免账号改密/禁用后
    WebSocket 通道仍能继续接收推送（与 HTTP get_current_user 保持一致）。
    """
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.user_id == user_id).first()
        task = db.query(Task).filter(Task.task_id == task_id).first()
        if not user or not user.is_active or not task:
            return False
        if int(user.token_version or 0) != token_version:
            return False
        return user.role == "admin" or task.created_by == user.user_id
    finally:
        db.close()


def _add_connection(task_id: str, connection: Connection) -> None:
    with _active_lock:
        _active_connections.setdefault(task_id, set()).add(connection)


def _remove_connection(task_id: str, connection: Connection) -> None:
    with _active_lock:
        connections = _active_connections.get(task_id)
        if not connections:
            return
        connections.discard(connection)
        if not connections:
            _active_connections.pop(task_id, None)


def _connection_snapshot(task_id: str) -> list[Connection]:
    with _active_lock:
        return list(_active_connections.get(task_id, set()))


@router.websocket("/ws/tasks/{task_id}")
async def task_progress(websocket: WebSocket, task_id: str, token: Optional[str] = Query(None)):
    auth_token = websocket.cookies.get("access_token") or token
    user_id, token_version = _verify_token(auth_token)
    if not user_id or not _authorize_task_subscription(user_id, task_id, token_version):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await websocket.accept()
    connection = (websocket, asyncio.get_running_loop())
    _add_connection(task_id, connection)
    await websocket.send_json({"event": "connected", "task_id": task_id})

    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        _remove_connection(task_id, connection)


async def _broadcast_on_loop(
    task_id: str,
    event: dict,
    owner_loop: asyncio.AbstractEventLoop,
) -> None:
    """只向属于当前 owner_loop 的连接发送，保证事件循环归属正确。"""
    connections = [
        connection
        for connection in _connection_snapshot(task_id)
        if connection[1] is owner_loop
    ]
    errors: list[Exception] = []

    async def send(connection: Connection) -> None:
        websocket, _loop = connection
        try:
            await websocket.send_json(event)
        except (WebSocketDisconnect, RuntimeError):
            _remove_connection(task_id, connection)
        except Exception as exc:
            errors.append(exc)

    await asyncio.gather(*(send(connection) for connection in connections))
    if errors:
        raise RuntimeError(f"WebSocket 广播失败：{errors[0]}") from errors[0]


async def broadcast_progress(task_id: str, event: dict) -> None:
    """在每个连接所属的事件循环上广播进度。"""
    loops = {loop for _websocket, loop in _connection_snapshot(task_id) if loop.is_running()}
    if not loops:
        return

    current_loop = asyncio.get_running_loop()
    for owner_loop in loops:
        if owner_loop is current_loop:
            await _broadcast_on_loop(task_id, event, owner_loop)
        else:
            future = asyncio.run_coroutine_threadsafe(
                _broadcast_on_loop(task_id, event, owner_loop),
                owner_loop,
            )
            await asyncio.wrap_future(future)


def broadcast_progress_sync(task_id: str, event: dict) -> None:
    """从同步线程把广播调度到连接所属的主事件循环。"""
    try:
        current_loop = asyncio.get_running_loop()
    except RuntimeError:
        current_loop = None

    if current_loop is not None:
        current_loop.create_task(broadcast_progress(task_id, event))
        return

    loops = {loop for _websocket, loop in _connection_snapshot(task_id) if loop.is_running()}
    futures = [
        asyncio.run_coroutine_threadsafe(
            _broadcast_on_loop(task_id, event, owner_loop),
            owner_loop,
        )
        for owner_loop in loops
    ]
    for future in futures:
        future.result(timeout=10)
