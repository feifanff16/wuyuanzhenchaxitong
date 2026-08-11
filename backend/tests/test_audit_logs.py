from __future__ import annotations

import json
import pytest
from sqlalchemy.orm import sessionmaker


def test_success_and_failed_user_operations_survive_session_rebuild(
    admin_client,
    db_session,
):
    from app.core.database import get_db
    from app.main import app

    payload = {
        "username": "audit_target",
        "password": "Audit123",
        "display_name": "审计目标",
        "role": "user",
    }
    assert admin_client.post("/api/admin/users", json=payload).status_code == 201
    assert admin_client.post("/api/admin/users", json=payload).status_code == 409

    bind = db_session.get_bind()
    db_session.close()
    rebuilt_session = sessionmaker(
        bind=bind,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )()

    def rebuilt_get_db():
        yield rebuilt_session

    app.dependency_overrides[get_db] = rebuilt_get_db
    try:
        response = admin_client.get(
            "/api/admin/logs",
            params={"action": "create_user", "user_id": "U_ADMIN", "page": 1, "page_size": 10},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["pagination"]["total"] == 2
        assert {item["result"] for item in body["logs"]} == {"success", "failed"}
        assert all(item["action"] == "create_user" for item in body["logs"])
        assert all(item["user"] == "admin_test" for item in body["logs"])
        assert all(item["target"] == "user:audit_target" for item in body["logs"])
        assert all(item["created_at"] for item in body["logs"])
        failed = next(item for item in body["logs"] if item["result"] == "failed")
        assert "用户名已存在" in failed["error_message"]

        fuzzy_user = admin_client.get(
            "/api/admin/logs",
            params={"action": "create_user", "user": "min_", "page_size": 10},
        ).json()
        assert fuzzy_user["pagination"]["total"] == 2
        assert all(item["user"] == "admin_test" for item in fuzzy_user["logs"])

        filtered = admin_client.get(
            "/api/admin/logs",
            params={"action": "create_user", "result": "failed", "page_size": 10},
        ).json()
        assert filtered["pagination"]["total"] == 1
        assert filtered["logs"][0]["result"] == "failed"
    finally:
        rebuilt_session.close()


def test_audit_payload_never_contains_plaintext_password(admin_client):
    secret = "NeverLogMe123"
    response = admin_client.post(
        "/api/admin/users",
        json={"username": "privacy_target", "password": secret, "role": "user"},
    )
    assert response.status_code == 201

    logs = admin_client.get("/api/admin/logs", params={"action": "create_user"}).json()["logs"]
    serialized = str(logs)
    assert secret not in serialized
    assert "password_hash" not in serialized


def test_admin_audit_write_failure_is_not_silently_swallowed(tmp_path, monkeypatch):
    from app.api import admin
    from app.models.user import User

    class BrokenSession:
        def add(self, _record):
            raise RuntimeError("audit database unavailable")

    monkeypatch.setattr(admin, "_project_root", lambda: tmp_path)
    actor = User(user_id="U_ADMIN", username="admin", role="admin")

    try:
        admin._append_admin_log(
            BrokenSession(),
            actor,
            "test_action",
            "test",
            "T1",
            "test audit failure",
        )
    except RuntimeError as exc:
        assert "audit database unavailable" in str(exc)
    else:
        raise AssertionError("审计写入失败被静默吞掉")


def test_auth_audit_write_failure_is_not_silently_swallowed():
    """认证审计写入失败时记录 warning 日志，不抛异常阻塞主流程（登录/改密等）。"""
    import logging
    from app.api.auth import _append_auth_log

    class BrokenSession:
        def add(self, _record):
            raise RuntimeError("auth audit database unavailable")

        def commit(self):
            raise AssertionError("add 失败后不应继续 commit")

    # 不应抛异常 —— 审计日志失败不能阻塞登录
    logger = logging.getLogger("app.api.auth")
    records: list[logging.LogRecord] = []

    class ListHandler(logging.Handler):
        def emit(self, record):
            records.append(record)

    handler = ListHandler()
    old_level = logger.level
    logger.setLevel(logging.WARNING)
    logger.addHandler(handler)
    try:
        _append_auth_log(BrokenSession(), "U1", "user1", "login_failed", commit=False)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)

    assert any(
        "认证日志写入失败" in r.getMessage() for r in records
    ), "认证审计写入失败应记录 warning 日志，不可静默吞掉"


def test_login_failure_records_ip_and_reason(client, admin_client):
    response = client.post(
        "/api/auth/login",
        json={"username": "user_a_test", "password": "wrong-password"},
    )
    assert response.status_code == 401

    logs = admin_client.get(
        "/api/admin/logs",
        params={"action": "login_failed", "result": "failed"},
    ).json()["logs"]
    assert len(logs) == 1
    assert logs[0]["ip"]
    assert "用户名或密码错误" in logs[0]["error_message"]


def test_access_denial_and_logout_are_persisted(user_a_client, admin_client):
    assert user_a_client.get("/api/admin/users").status_code == 403
    assert user_a_client.post("/api/auth/logout").status_code == 200

    denied = admin_client.get(
        "/api/admin/logs",
        params={"action": "access_denied", "user_id": "U_USER_A"},
    ).json()["logs"]
    logout = admin_client.get(
        "/api/admin/logs",
        params={"action": "logout", "user_id": "U_USER_A"},
    ).json()["logs"]
    assert len(denied) == 1
    assert denied[0]["result"] == "failed"
    assert len(logout) == 1
    assert logout[0]["result"] == "success"


def test_failed_password_change_is_audited_without_passwords(user_a_client, admin_client):
    old_secret = "WrongOld123"
    new_secret = "NewSecret123"
    response = user_a_client.put(
        "/api/auth/password",
        json={"old_password": old_secret, "new_password": new_secret},
    )
    assert response.status_code == 400

    logs = admin_client.get(
        "/api/admin/logs",
        params={"action": "change_password", "user_id": "U_USER_A", "result": "failed"},
    ).json()["logs"]
    assert len(logs) == 1
    serialized = str(logs)
    assert old_secret not in serialized
    assert new_secret not in serialized
    assert "旧密码不正确" in logs[0]["error_message"]


def test_handled_admin_mutation_failures_are_audited(admin_client):
    missing_user = admin_client.put(
        "/api/admin/users/U_MISSING",
        json={"display_name": "missing"},
    )
    missing_algorithm = admin_client.put(
        "/api/admin/algorithms/A_MISSING/enable",
        json={"enabled": True},
    )
    assert missing_user.status_code == 404
    assert missing_algorithm.status_code == 404

    user_logs = admin_client.get(
        "/api/admin/logs",
        params={"action": "update_user", "result": "failed"},
    ).json()["logs"]
    algorithm_logs = admin_client.get(
        "/api/admin/logs",
        params={"action": "toggle_algorithm_enabled", "result": "failed"},
    ).json()["logs"]
    assert any(item["target"] == "user:U_MISSING" for item in user_logs)
    assert any(item["target"] == "algorithm:A_MISSING" for item in algorithm_logs)


def test_file_log_fallback_keeps_structured_filter_and_pagination_contract(storage_root):
    from app.api import admin

    class BrokenSession:
        def query(self, _model):
            raise RuntimeError("database unavailable")

    log_dir = storage_root / "system_logs"
    log_dir.mkdir(parents=True)
    (log_dir / "app.log").write_text(
        "[2026-07-19 10:00:00] [INFO] 管理员操作 user=admin user_id=U_ADMIN action=create_user "
        "target=user:U1 result=success ip=127.0.0.1 detail=创建成功\n"
        "[2026-07-19 10:01:00] [INFO] 管理员操作 user=admin user_id=U_ADMIN action=create_user "
        "target=user:U2 result=failed ip=127.0.0.1 detail=用户已存在\n",
        encoding="utf-8",
    )
    response = admin.get_system_logs(
        page=1,
        page_size=1,
        action="create_user",
        user_id="U_ADMIN",
        result="failed",
        db=BrokenSession(),
    )

    assert response["source"] == "file_fallback"
    assert response["pagination"] == {
        "page": 1,
        "page_size": 1,
        "total": 1,
        "total_pages": 1,
    }
    assert len(response["logs"]) == 1
    item = response["logs"][0]
    assert item["action"] == "create_user"
    assert item["target_type"] == "user"
    assert item["target_id"] == "U2"
    assert item["user_id"] == "U_ADMIN"
    assert item["result"] == "failed"
    assert item["error_message"] == "用户已存在"
    assert item["source"] == "file"

    fuzzy_response = admin.get_system_logs(
        page=1,
        page_size=10,
        action="create_user",
        user="dmi",
        db=BrokenSession(),
    )
    assert fuzzy_response["pagination"]["total"] == 2
    assert {item["user"] for item in fuzzy_response["logs"]} == {"admin"}


def test_algorithm_registration_success_and_upload_rejection_are_audited(
    admin_client,
    tmp_path,
    monkeypatch,
):
    from app.api import admin
    from app.core.config import settings

    monkeypatch.setattr(admin, "_project_root", lambda: tmp_path)
    monkeypatch.setattr(settings, "ALGORITHM_ROOT", str(tmp_path / "algorithms"))
    registered = admin_client.post(
        "/api/admin/algorithms/remote",
        json={
            "algorithm_id": "remote_audit_test",
            "algorithm_name": "远程审计测试",
            "algorithm_type": "sorting",
            "agent_url": "http://agent-user:url-secret@127.0.0.1:19001/agent?token=query-secret",
            "params": {"threshold": 0.5},
        },
    )
    rejected = admin_client.post(
        "/api/admin/algorithms/upload",
        files={"file": ("algorithm.txt", b"not a zip", "text/plain")},
    )
    assert registered.status_code == 201
    assert rejected.status_code == 400
    manifest_path = tmp_path / "algorithms" / "remote_audit_test" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["params"]["api_token"] = "old-parameter-secret"
    manifest["param_metadata"] = {
        "threshold": {"editable": True},
        "api_token": {"editable": True},
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    updated = admin_client.put(
        "/api/admin/algorithms/remote_audit_test/params",
        json={"params": {"threshold": 0.7, "api_token": "parameter-secret"}},
    )
    assert updated.status_code == 200

    success_logs = admin_client.get(
        "/api/admin/logs",
        params={"action": "register_remote_algorithm", "result": "success"},
    ).json()["logs"]
    failed_logs = admin_client.get(
        "/api/admin/logs",
        params={"action": "upload_algorithm", "result": "failed"},
    ).json()["logs"]
    parameter_logs = admin_client.get(
        "/api/admin/logs",
        params={"action": "update_algorithm_params", "result": "success"},
    ).json()["logs"]
    assert any(item["target"] == "algorithm:remote_audit_test" for item in success_logs)
    assert any(item["target"] == "algorithm_package:algorithm.txt" for item in failed_logs)
    serialized = str(success_logs + parameter_logs)
    assert "url-secret" not in serialized
    assert "query-secret" not in serialized
    assert "parameter-secret" not in serialized
    assert "old-parameter-secret" not in serialized
    assert "[REDACTED]" in serialized


def test_remote_registration_restores_files_and_writes_no_success_mirror_when_commit_fails(
    admin_client,
    db_session,
    tmp_path,
    monkeypatch,
):
    from app.api import admin
    from app.core.config import settings
    from app.models.algorithm import AlgorithmInfo

    algorithms_dir = tmp_path / "algorithms"
    algorithms_dir.mkdir(parents=True)
    registry_path = algorithms_dir / "algorithm_registry.json"
    original_registry = b'{"params": {}, "active_sorting": "original"}\n'
    registry_path.write_bytes(original_registry)
    monkeypatch.setattr(admin, "_project_root", lambda: tmp_path)
    monkeypatch.setattr(settings, "ALGORITHM_ROOT", str(algorithms_dir))

    def fail_commit():
        raise RuntimeError("injected commit failure")

    monkeypatch.setattr(db_session, "commit", fail_commit)
    with pytest.raises(RuntimeError, match="injected commit failure"):
        admin_client.post(
            "/api/admin/algorithms/remote",
            json={
                "algorithm_id": "rollback_remote",
                "algorithm_name": "回滚测试",
                "algorithm_type": "sorting",
                "agent_url": "http://127.0.0.1:19002",
            },
        )

    assert registry_path.read_bytes() == original_registry
    assert not (algorithms_dir / "rollback_remote").exists()
    assert not (tmp_path / "storage" / "system_logs" / "app.log").exists()
    assert db_session.query(AlgorithmInfo).filter(
        AlgorithmInfo.algorithm_id == "rollback_remote"
    ).first() is None
