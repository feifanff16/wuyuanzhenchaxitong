from __future__ import annotations

import pytest
from starlette.websockets import WebSocketDisconnect

from app.api import ws


def _create_task(client, name: str) -> dict:
    response = client.post("/api/tasks", json={"task_name": name})
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture(autouse=True)
def websocket_database(db_session, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(ws, "SessionLocal", lambda: db_session, raising=False)


def test_user_cannot_subscribe_to_another_users_task(user_a_client, user_b_client):
    other_task = _create_task(user_b_client, "用户 B 的 WebSocket 任务")

    with pytest.raises(WebSocketDisconnect) as error:
        with user_a_client.websocket_connect(f"/ws/tasks/{other_task['task_id']}"):
            pass

    assert error.value.code == 1008


def test_task_owner_can_subscribe(user_a_client):
    task = _create_task(user_a_client, "用户 A 的 WebSocket 任务")

    with user_a_client.websocket_connect(f"/ws/tasks/{task['task_id']}") as websocket:
        message = websocket.receive_json()

    assert message == {"event": "connected", "task_id": task["task_id"]}


def test_admin_can_subscribe_to_any_task(admin_client, user_b_client):
    other_task = _create_task(user_b_client, "管理员可订阅的任务")

    with admin_client.websocket_connect(f"/ws/tasks/{other_task['task_id']}") as websocket:
        message = websocket.receive_json()

    assert message == {"event": "connected", "task_id": other_task["task_id"]}

