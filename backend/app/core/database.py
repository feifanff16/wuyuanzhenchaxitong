"""数据库引擎和会话管理。"""

from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker, Session
from typing import Generator

from app.core.config import settings
from app.models.base import Base

_connect_args: dict = {}
if "sqlite" in settings.DATABASE_URL:
    _connect_args["check_same_thread"] = False
    _database_name = make_url(settings.DATABASE_URL).database
    if _database_name and _database_name != ":memory:":
        Path(_database_name).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)

engine = create_engine(
    settings.DATABASE_URL,
    connect_args=_connect_args,
    echo=settings.DEBUG,
)

# ── SQLite WAL 模式 ──────────────────────────────────────────────
# 默认 rollback journal 模式下写锁会阻塞所有读操作（包括状态轮询
# 和取消请求），导致前端在 persist 阶段（90%）"卡死"。
# WAL 模式允许读写并发：一个写事务 + 多个读事务同时进行。
if "sqlite" in settings.DATABASE_URL:

    @event.listens_for(engine, "connect")
    def _set_sqlite_wal(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
