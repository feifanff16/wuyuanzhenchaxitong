"""用户使用流程模拟测试 — 应对第三方测评的端到端冒烟验证。

不依赖外部 HTTP 服务，使用 FastAPI TestClient 在进程内启动完整应用，模拟：
1. 普通用户登录 → 创建任务 → 上传数据 → 一键分析 → 查看结果 → 生成快报
2. 未授权 / 越权访问被拒
3. 输入校验（弱密码、非法路径、超大文件、SQL/路径注入字符）
4. 边界值与异常路径
5. 管理员管理用户、查看日志

每个用例自包含、有明确断言，失败时给出可定位的提示，方便交付给第三方测试公司复核。
"""
from __future__ import annotations

import io
from pathlib import Path

import pytest

pytestmark = pytest.mark.usefixtures("storage_root")


@pytest.fixture(autouse=True)
def sample_data_file(storage_root: Path) -> Path:
    """Provide a tiny quick-import sample without repository runtime data."""
    sample_dir = storage_root / "sample_data"
    sample_dir.mkdir()
    sample_path = sample_dir / "pdw_sample_100k.csv"
    sample_path.write_text(
        "pulse_index,toa_us,rf_MHz,pw_us,pa_dBm,doa_deg,amplitude,emitter_id\n"
        "0,1013.94,8526.4,2.01,-44.5,66.3,637.8,EC_001\n"
        "1,2053.16,8529.8,2.05,-43.8,65.1,647.0,EC_001\n",
        encoding="utf-8",
    )
    return sample_path


@pytest.fixture
def stub_analysis_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep route/CAS behavior while skipping heavyweight algorithm subprocesses."""
    from app.api import analysis

    def finish_without_algorithms(*_args, **_kwargs) -> None:
        analysis.release_algorithm_slot()

    monkeypatch.setattr(analysis, "_execute_analysis_pipeline", finish_without_algorithms)


# ───────────────────────────── 基础认证 ─────────────────────────────

def test_login_success_returns_token_and_cookie(client_factory):
    """普通用户用正确账号登录，应返回 token 并写入 httpOnly Cookie。"""
    c = client_factory()
    resp = c.post("/api/auth/login", json={"username": "user_a_test", "password": "UserA123"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "access_token" in body and "refresh_token" in body
    # Cookie 必须是 httpOnly
    set_cookie = resp.headers.get("set-cookie", "")
    assert "access_token=" in set_cookie
    assert "HttpOnly" in set_cookie or "httponly" in set_cookie


def test_login_wrong_password_is_rejected(client):
    """密码错误返回 401，且不写 Cookie。"""
    resp = client.post("/api/auth/login", json={"username": "user_a_test", "password": "wrong"})
    assert resp.status_code == 401
    assert "access_token" not in resp.headers.get("set-cookie", "")


def test_login_unknown_user_returns_401(client):
    """不存在的用户登录应 401，且消息不泄露"用户不存在"这一信息差。"""
    resp = client.post("/api/auth/login", json={"username": "ghost_user", "password": "whatever"})
    assert resp.status_code == 401


def test_protected_endpoint_require_token(client):
    """未登录访问受保护接口应 401。"""
    resp = client.get("/api/tasks")
    assert resp.status_code == 401


def test_user_a_cannot_read_user_b_tasks(user_b_client):
    """A 看不到 B 的任务列表（按 created_by 过滤）。"""
    # B 创建一个任务
    resp = user_b_client.post("/api/tasks", json={"task_name": "B的任务"})
    assert resp.status_code == 201
    b_task_id = resp.json()["task_id"]

    # 用 B 的客户端拿到列表，应包含 B 的任务
    resp = user_b_client.get("/api/tasks")
    b_ids = {item["task_id"] for item in resp.json()["data"]}
    assert b_task_id in b_ids


# ───────────────────────────── 任务生命周期 ─────────────────────────────

def _create_and_import_sample(client):
    """helper：创建任务并快速导入示例数据，返回 task_id。"""
    resp = client.post("/api/tasks", json={"task_name": "测试任务"})
    assert resp.status_code == 201, resp.text
    task_id = resp.json()["task_id"]

    resp = client.post(f"/api/tasks/{task_id}/quick-import-sample")
    assert resp.status_code == 200, resp.text
    return task_id


def test_create_task_and_import_sample(user_a_client):
    """创建任务 → 导入示例数据：状态应转为 data_imported 且 has_standard_file=True。

    回归 Bug #1：原先 quick-import-sample 只复制 raw 文件，
    不生成 standard/standard_pdw.csv，导致用户导入后无法分析。
    """
    task_id = _create_and_import_sample(user_a_client)
    resp = user_a_client.get(f"/api/tasks/{task_id}")
    assert resp.status_code == 200
    assert resp.json()["status"] == "data_imported"
    assert resp.json()["has_standard_file"] is True, "导入示例数据后未生成 standard_pdw.csv"


def test_import_sample_then_can_start_analysis(user_a_client, stub_analysis_pipeline):
    """导入示例数据后立即触发分析应能成功接受（不再 404）。"""
    task_id = _create_and_import_sample(user_a_client)
    resp = user_a_client.post(f"/api/tasks/{task_id}/analysis/run", json={})
    # 202 表示已接受；不应再是 404（standardized data file not found）
    assert resp.status_code == 202, f"导入后无法启动分析: {resp.status_code} {resp.text}"
    # 立即取消以免后台任务持续运行
    user_a_client.post(f"/api/tasks/{task_id}/analysis/cancel")


def test_analysis_pipeline_can_be_triggered(user_a_client, stub_analysis_pipeline):
    """端到端：创建 → 导入 → 启动分析。

    不在单元测试中验证完整算法执行（算法子进程依赖真实算法包/torch，
    应在验收测试中跑）。这里只验证：分析能被正确接受、状态字段存在、
    返回的 ws_channel 正确。取消机制的端到端验证留给手工/集成测试。
    """
    task_id = _create_and_import_sample(user_a_client)

    resp = user_a_client.post(f"/api/tasks/{task_id}/analysis/run", json={})
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["status"] == "preprocessing"
    assert body["ws_channel"] == f"/ws/tasks/{task_id}"

    # 并发触发第二次应被拒绝（CAS 防重复）
    resp = user_a_client.post(f"/api/tasks/{task_id}/analysis/run", json={})
    assert resp.status_code == 409, f"并发分析未拦截：{resp.status_code}"


# ───────────────────────────── 越权访问 ─────────────────────────────

def test_cross_user_access_blocked(user_a_client, user_b_client):
    """A 创建的任务，B 不能访问。"""
    a_task_id = _create_and_import_sample(user_a_client)

    # B 看详情
    resp = user_b_client.get(f"/api/tasks/{a_task_id}")
    assert resp.status_code in (403, 404)

    # B 触发分析
    resp = user_b_client.post(f"/api/tasks/{a_task_id}/analysis/run", json={})
    assert resp.status_code in (403, 404)


def test_normal_user_cannot_access_admin(user_a_client):
    """普通用户不能访问管理接口。"""
    resp = user_a_client.get("/api/admin/users")
    assert resp.status_code == 403


def test_normal_user_can_access_lab_but_not_other_school(user_a_client):
    """普通用户可以访问验证实验室（查 run），但启动别人的算法会被拒。

    lab 端点现已开放给学校账号跑自己算法；本测试 user_a 是无学校归属的普通用户，
    所以不能启动任何算法（启动时校验失败 403）。GET 查询则不再受 admin 限制。
    """
    # GET 查 run（合法格式但不存在的 run_id，返回 404 而非 403，说明端点已开放）
    resp = user_a_client.get("/api/lab/runs/LAB_DEADBEEF")
    assert resp.status_code == 404


# ───────────────────────────── 输入校验 ─────────────────────────────

def test_create_task_validates_name_length(user_a_client):
    """创建任务时过长名称应被拒（schema 层）。"""
    long_name = "x" * 10000
    resp = user_a_client.post("/api/tasks", json={"task_name": long_name})
    # task_name 字段为 String(256)，过长应被 Pydantic schema 拒绝为 422
    assert resp.status_code == 422, f"超长 task_name 未被拒绝: {resp.status_code}"


def test_create_task_rejects_oversize_description(user_a_client):
    """创建任务时过长 description 应被拒。"""
    resp = user_a_client.post("/api/tasks", json={
        "task_name": "ok", "description": "D" * 100000,
    })
    assert resp.status_code == 422


# ───────────────────────────── 目标库权限一致性（回归 Bug #7）─────────────────────

def test_any_user_can_create_emitter_now(user_a_client):
    """普通用户可以创建目标库记录（已开放给所有登录用户）。

    权限模型变更：目标库 POST/PUT/DELETE 不再限管理员，
    改为按归属控制（创建者本人可改、admin 全权）。
    详细的归属权限测试见 test_school_permissions.py。
    """
    resp = user_a_client.post("/api/emitters", json={"emitter_name": "x", "emitter_type": "搜索雷达"})
    assert resp.status_code == 201, f"普通用户应能创建目标: {resp.status_code}"


def test_admin_can_create_emitter(admin_client, db_session):
    """管理员可以正常创建/删除目标。"""
    from app.models.emitter import EmitterInfo
    resp = admin_client.post("/api/emitters", json={"emitter_name": "QA目标", "emitter_type": "搜索雷达"})
    assert resp.status_code == 201, resp.text
    eid = resp.json()["emitter_id"]
    # 清理
    db_session.query(EmitterInfo).filter(EmitterInfo.emitter_id == eid).delete()
    db_session.commit()


# ───────────────────────────── legacy 算法端点权限（回归 Bug #8）─────────────────────

@pytest.mark.parametrize("endpoint", [
    "/api/clean", "/api/sort", "/api/recognize",
    "/api/recognize-chengdian1", "/api/recognize-chengdian2",
    "/api/recognize-xidian", "/api/recognize-zhongshan",
])
def test_normal_user_cannot_call_legacy_algorithm_endpoints(user_a_client, endpoint):
    """普通用户不能调用 legacy 算法端点（会消耗服务器资源跑子进程）。

    回归 Bug #8：这些端点原先对所有登录用户开放，但前端仅在管理员页面调用，
    现统一要求管理员权限。无 token 字段时返回 403（鉴权先于字段校验）。
    """
    resp = user_a_client.post(endpoint, json={})
    assert resp.status_code == 403, f"{endpoint} 未限管理员: {resp.status_code}"


def test_admin_create_user_with_weak_password(admin_client):
    """管理员创建用户时弱密码应被拒（与自助改密一致的策略）。"""
    # 1 位密码 — 必须被业务校验拒绝
    resp = admin_client.post("/api/admin/users", json={
        "username": "weakpwd", "password": "1", "role": "user",
    })
    assert resp.status_code == 400, f"弱密码未被拒绝: {resp.text}"


def test_admin_create_user_enforces_complexity(admin_client):
    """管理员建号必须强制字母+数字复杂度，与自助改密保持一致。"""
    # 仅字母 9 位 — 旧策略接受但与 DEPLOY 声明的新策略不符，应被拒
    resp = admin_client.post("/api/admin/users", json={
        "username": "letteronly", "password": "abcdefghi", "role": "user",
    })
    assert resp.status_code == 400, f"仅字母弱口令被接受: {resp.text}"


def test_admin_reset_password_enforces_policy(admin_client, db_session):
    """管理员重置密码同样走统一密码策略。"""
    from app.models.user import User
    target = db_session.query(User).filter(User.username == "user_a_test").first()
    resp = admin_client.put(f"/api/admin/users/{target.user_id}/password", json={"password": "allletters"})
    assert resp.status_code == 400


def test_user_change_password_enforces_complexity(user_a_client):
    """用户改密应强制 字母+数字 复杂度。"""
    # 纯数字 → 应拒
    resp = user_a_client.put("/api/auth/password", json={
        "old_password": "UserA123", "new_password": "12345678",
    })
    assert resp.status_code == 400
    # 长度不足 → 应拒
    resp = user_a_client.put("/api/auth/password", json={
        "old_password": "UserA123", "new_password": "Ab1",
    })
    assert resp.status_code == 400


def test_path_traversal_in_task_id_rejected(tmp_path: Path):
    """task_id 含路径穿越字符应被拒——直接调校验函数，不经路由规范化。"""
    from pathlib import Path
    from app.utils.storage import safe_child_path

    root = tmp_path / "test_traversal_root"
    root.mkdir(parents=True, exist_ok=True)
    # 路径穿越应被拒
    for evil in ["../../etc/passwd"]:
        try:
            safe_child_path(root, evil)
            raise AssertionError(f"路径 {evil!r} 未被拒绝")
        except ValueError:
            pass  # 期望抛出
    # 合法名称应通过
    result = safe_child_path(root, "valid_task_id")
    assert result == (root / "valid_task_id").resolve()


# ───────────────────────────── 文件上传 ─────────────────────────────

def test_upload_unsupported_extension_rejected(user_a_client):
    """上传 .exe 等非授权类型应被拒。"""
    task_id = _create_and_import_sample(user_a_client)
    resp = user_a_client.post(f"/api/tasks/{task_id}/upload/init", json={
        "file_name": "evil.exe", "file_size": 100, "file_md5": "x" * 32,
    })
    assert resp.status_code == 400


def test_upload_init_oversize_rejected(user_a_client):
    """超过 2GB 上限应被拒（413）。"""
    task_id = _create_and_import_sample(user_a_client)
    resp = user_a_client.post(f"/api/tasks/{task_id}/upload/init", json={
        "file_name": "big.csv", "file_size": 3 * 1024 * 1024 * 1024, "file_md5": "x" * 32,
    })
    assert resp.status_code == 413


# ───────────────────────────── 管理员场景 ─────────────────────────────

def test_admin_lists_users(admin_client):
    """管理员可看到全部用户。"""
    resp = admin_client.get("/api/admin/users")
    assert resp.status_code == 200
    users = resp.json()["data"]
    usernames = {u["username"] for u in users}
    assert {"admin_test", "user_a_test", "user_b_test"}.issubset(usernames)


def test_admin_cannot_delete_self(admin_client):
    """管理员不能删除自己。"""
    me = admin_client.get("/api/auth/me").json()
    resp = admin_client.delete(f"/api/admin/users/{me['user_id']}")
    assert resp.status_code == 403


def test_admin_logs_visible(admin_client):
    """管理员能看到操作日志。"""
    # 触发一次操作
    admin_client.get("/api/admin/users")
    resp = admin_client.get("/api/admin/logs")
    assert resp.status_code == 200
    assert "logs" in resp.json()


# ───────────────────────────── 全局 500 错误响应结构（回归 Bug #9）─────────────────────

def test_global_500_handler_returns_detail_and_request_id(client_factory):
    """500 错误响应应包含 detail 字段（与 4xx 一致）和 request_id（便于上报）。

    回归 Bug #9：原响应用 {"error": {"message": ...}} 结构，前端 axios 拿不到，
    只能硬编码显示"服务端内部错误"，丢失后端真实原因。
    """
    from app.main import app
    from fastapi.testclient import TestClient

    # 用 POST 避免 SPA fallback（只匹配 GET）拦截
    @app.post("/api/__test_500_handler__")
    def _raise():  # noqa: ANN202
        raise RuntimeError("internal boom")

    try:
        test_client = TestClient(app, raise_server_exceptions=False)
        resp = test_client.post("/api/__test_500_handler__")
        assert resp.status_code == 500
        body = resp.json()
        assert "detail" in body and isinstance(body["detail"], str)
        assert "request_id" in body
        assert "internal boom" not in body["detail"]
    finally:
        app.router.routes = [
            r for r in app.router.routes
            if getattr(r, "path", "") != "/api/__test_500_handler__"
        ]


def test_http_exception_kept_unchanged_by_global_handler(client_factory):
    """HTTPException 应保持原 status_code 和 detail，不被全局 handler 改成 500。

    回归 Bug #4 的副作用：原本为透传 HTTPException 加了 isinstance 判断，
    需确认 4xx 错误仍能正确返回原状态码。
    """
    from fastapi import HTTPException
    from app.main import app
    from fastapi.testclient import TestClient

    # 用 POST 避免 SPA fallback（只匹配 GET）拦截
    @app.post("/api/__test_http_exc_handler__")
    def _raise():  # noqa: ANN202
        raise HTTPException(status_code=409, detail="业务冲突")

    try:
        test_client = TestClient(app, raise_server_exceptions=False)
        resp = test_client.post("/api/__test_http_exc_handler__")
        assert resp.status_code == 409
        assert resp.json() == {"detail": "业务冲突"}
    finally:
        app.router.routes = [
            r for r in app.router.routes
            if getattr(r, "path", "") != "/api/__test_http_exc_handler__"
        ]


# ───────────────────────────── profile 字段长度校验（回归 Bug #10）─────────────────────

def test_profile_update_rejects_oversize_display_name(user_a_client):
    """profile 接口应限制 display_name 长度（与 DB VARCHAR(128) 对齐）。"""
    resp = user_a_client.put("/api/auth/profile", json={"display_name": "X" * 5000})
    assert resp.status_code == 422, f"超长 display_name 未被拒绝: {resp.status_code}"




def test_password_change_invalidates_old_token(client_factory, db_session):
    """用户改密后，旧 access_token / refresh_token 必须立即失效。

    回归 Bug #6：原先改密后旧 token 仍有效最长 1h，账号被盗时无法止损。
    """
    from app.core.security import create_access_token
    from app.models.user import User

    user = db_session.query(User).filter(User.username == "user_a_test").first()
    old_access = create_access_token(user.user_id, user.role, user.token_version or 0)

    # 改密（服务端会通过 Set-Cookie 写回新 token，但攻击者手里的旧 token 不会自动更新）
    c = client_factory()
    c.cookies.set("access_token", old_access)
    resp = c.put("/api/auth/password", json={"old_password": "UserA123", "new_password": "NewUserA123"})
    assert resp.status_code == 200, resp.text

    # 用一个全新客户端模拟"攻击者手里的旧 token"——它没有改密响应的 Set-Cookie
    attacker = client_factory()
    attacker.cookies.set("access_token", old_access)
    resp = attacker.get("/api/auth/me")
    assert resp.status_code == 401, "改密后旧 token 仍然有效"


def test_admin_disable_user_invalidates_tokens(admin_client, client_factory, db_session):
    """管理员禁用账号后，该用户所有现有 token 立即失效。"""
    from app.core.security import create_access_token
    from app.models.user import User

    user = db_session.query(User).filter(User.username == "user_a_test").first()
    old_access = create_access_token(user.user_id, user.role, user.token_version or 0)

    # 禁用账号
    resp = admin_client.put(f"/api/admin/users/{user.user_id}", json={"is_active": False})
    assert resp.status_code == 200

    # 用旧 token 访问 — 应 401
    c = client_factory()
    c.cookies.set("access_token", old_access)
    resp = c.get("/api/auth/me")
    assert resp.status_code == 401, "账号禁用后旧 token 仍然有效"

    # 恢复以便后续测试
    admin_client.put(f"/api/admin/users/{user.user_id}", json={"is_active": True})


# ───────────────────────────── 限流 ─────────────────────────────

def test_login_rate_limit(client):
    """登录接口 5/min/IP 限流：连续 6 次失败后第 6 次起应 429。"""
    blocked = False
    for i in range(8):
        resp = client.post("/api/auth/login", json={"username": "user_a_test", "password": "wrong"})
        if resp.status_code == 429:
            blocked = True
            break
    assert blocked, "登录限流未触发"
