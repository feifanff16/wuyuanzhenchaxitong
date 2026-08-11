from __future__ import annotations

import pytest

from app.models.log import OperationLog


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("get", "/api/admin/users", None),
        ("get", "/api/admin/users/U_USER_B", None),
        (
            "post",
            "/api/admin/users",
            {
                "username": "forbidden_create",
                "password": "Forbidden123",
                "display_name": "越权新增",
                "role": "user",
            },
        ),
        ("put", "/api/admin/users/U_USER_B", {"display_name": "越权修改"}),
        ("put", "/api/admin/users/U_USER_B/password", {"password": "Forbidden123"}),
        ("delete", "/api/admin/users/U_USER_B", None),
    ],
)
def test_normal_user_gets_403_for_every_user_management_operation(
    user_a_client,
    method: str,
    path: str,
    payload: dict | None,
):
    request = getattr(user_a_client, method)
    response = request(path, json=payload) if payload is not None else request(path)

    assert response.status_code == 403


def test_admin_can_create_query_edit_deactivate_reset_and_delete_user(admin_client):
    created = admin_client.post(
        "/api/admin/users",
        json={
            "username": "managed_user",
            "password": "Managed123",
            "display_name": "待管理用户",
            "role": "user",
        },
    )
    assert created.status_code == 201, created.text
    user_id = created.json()["user_id"]

    listed = admin_client.get("/api/admin/users", params={"keyword": "managed_user"})
    assert listed.status_code == 200
    assert [item["user_id"] for item in listed.json()["data"]] == [user_id]

    updated = admin_client.put(
        f"/api/admin/users/{user_id}",
        json={"display_name": "已停用用户", "is_active": False},
    )
    assert updated.status_code == 200
    assert updated.json()["display_name"] == "已停用用户"
    assert updated.json()["is_active"] is False

    reset = admin_client.put(
        f"/api/admin/users/{user_id}/password",
        json={"password": "Reset1234"},
    )
    assert reset.status_code == 200

    deleted = admin_client.delete(f"/api/admin/users/{user_id}")
    assert deleted.status_code == 200
    assert admin_client.get(f"/api/admin/users/{user_id}").status_code == 404


def test_deactivated_user_cannot_log_in(admin_client, client, db_session):
    deactivated = admin_client.put(
        "/api/admin/users/U_USER_A",
        json={"is_active": False},
    )
    assert deactivated.status_code == 200

    response = client.post(
        "/api/auth/login",
        json={"username": "user_a_test", "password": "UserA123"},
    )

    assert response.status_code == 401
    log = (
        db_session.query(OperationLog)
        .filter(OperationLog.action == "login_disabled")
        .order_by(OperationLog.created_at.desc())
        .first()
    )
    assert log is not None
    assert log.result == "failed"


def test_normal_user_changes_only_own_password(user_a_client, client):
    changed = user_a_client.put(
        "/api/auth/password",
        json={"old_password": "UserA123", "new_password": "UserA456"},
    )
    assert changed.status_code == 200

    old_login = client.post(
        "/api/auth/login",
        json={"username": "user_a_test", "password": "UserA123"},
    )
    new_login = client.post(
        "/api/auth/login",
        json={"username": "user_a_test", "password": "UserA456"},
    )
    other_login = client.post(
        "/api/auth/login",
        json={"username": "user_b_test", "password": "UserB123"},
    )

    assert old_login.status_code == 401
    assert new_login.status_code == 200
    assert other_login.status_code == 200
