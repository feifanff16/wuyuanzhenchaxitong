from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    """每个测试前清空 slowapi 的内存限流计数，避免跨测试用例污染。

    登录接口限流 5/min/IP，TestClient 的 IP 固定为 "testclient"，
    多个测试文件中的登录调用会累计触发 429，污染后续测试。
    """
    try:
        from app.utils.limiter import limiter
        limiter._storage.reset()
    except Exception:
        pass
    yield


@pytest.fixture
def csv_upload() -> dict[str, tuple[str, bytes, str]]:
    content = (
        b"pulse_index,toa_s,rf_MHz,pw_us,pa_dBm,doa_deg\n"
        b"1,0.001,1000,2.5,-30,45\n"
    )
    return {"file": ("input.csv", content, "text/csv")}


@pytest.fixture
def storage_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    from app.core.config import settings

    root = tmp_path / "storage"
    root.mkdir()
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(root))
    return root


@pytest.fixture
def db_session(storage_root: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    import app.models  # noqa: F401 - register all mapped tables on Base.metadata
    from app.core.security import hash_password
    from app.models.base import Base
    from app.models.user import User

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    testing_session = sessionmaker(
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
        bind=engine,
    )
    Base.metadata.create_all(bind=engine)

    # Background analysis code creates its own session instead of using the
    # FastAPI get_db dependency. Bind that session factory to the same isolated
    # in-memory database so tests never depend on a repository-side SQLite file.
    from app.api import analysis

    monkeypatch.setattr(analysis, "SessionLocal", testing_session)

    session = testing_session()
    session.add_all(
        [
            User(
                user_id="U_ADMIN",
                username="admin_test",
                password_hash=hash_password("Admin123"),
                display_name="测试管理员",
                role="admin",
                is_active=True,
            ),
            User(
                user_id="U_USER_A",
                username="user_a_test",
                password_hash=hash_password("UserA123"),
                display_name="测试用户 A",
                role="user",
                is_active=True,
            ),
            User(
                user_id="U_USER_B",
                username="user_b_test",
                password_hash=hash_password("UserB123"),
                display_name="测试用户 B",
                role="user",
                is_active=True,
            ),
        ]
    )
    session.commit()

    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture
def client_factory(db_session: Any) -> Iterator[Callable[[str | None, str | None], Any]]:
    from fastapi.testclient import TestClient

    from app.core.database import get_db
    from app.core.security import create_access_token
    from app.main import app

    clients: list[TestClient] = []

    def override_get_db() -> Iterator[Any]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    def create_client(user_id: str | None = None, role: str | None = None) -> TestClient:
        test_client = TestClient(app)
        if user_id is not None and role is not None:
            test_client.cookies.set("access_token", create_access_token(user_id, role))
        clients.append(test_client)
        return test_client

    try:
        yield create_client
    finally:
        for test_client in clients:
            test_client.close()
        app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def client(client_factory: Callable[[str | None, str | None], Any]) -> Any:
    return client_factory(None, None)


@pytest.fixture
def admin_client(client_factory: Callable[[str | None, str | None], Any]) -> Any:
    return client_factory("U_ADMIN", "admin")


@pytest.fixture
def user_a_client(client_factory: Callable[[str | None, str | None], Any]) -> Any:
    return client_factory("U_USER_A", "user")


@pytest.fixture
def user_b_client(client_factory: Callable[[str | None, str | None], Any]) -> Any:
    return client_factory("U_USER_B", "user")
