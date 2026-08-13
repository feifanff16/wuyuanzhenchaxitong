"""FastAPI 应用主入口。"""

import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.openapi.utils import get_openapi
from slowapi.errors import RateLimitExceeded
from slowapi import _rate_limit_exceeded_handler

from app.core.config import settings
from app.core.database import engine, Base
from app.utils.limiter import limiter
from app.api import auth, tasks, data, analysis, results, emitters, reports, admin, lab, storage_admin, validation_legacy, ws, algorithms, radar_library, recognition_training


logger = logging.getLogger(__name__)


def _lightweight_migrations(target_engine=None) -> None:
    """启动期轻量列迁移：检查并补齐已有表缺失的列。

    SQLAlchemy 的 create_all 只建新表，不会给已有表加列。这里用幂等的
    "检查列存在 → 缺失则 ALTER TABLE ADD COLUMN" 方式补列，避免强依赖 alembic。
    新增列时在此追加一条记录即可。

    target_engine 仅用于测试注入；生产启动不传，默认用全局 engine。
    """
    from sqlalchemy import text, inspect

    target = target_engine or engine
    inspector = inspect(target)
    # (表名, 列名, 列定义 SQL)
    pending_columns = [
        ("sorting_result", "confirmed_by", "VARCHAR(64)"),
        ("sorting_result", "remark", "TEXT"),
        ("recognition_result", "remark", "TEXT"),
        # OperationLog 加结果字段
        ("operation_log", "result", "VARCHAR(32)"),
        ("operation_log", "before_value", "TEXT"),
        ("operation_log", "after_value", "TEXT"),
        ("operation_log", "error_message", "TEXT"),
        # User 加安全问题字段（忘记密码功能）
        ("user_info", "security_question", "VARCHAR(256)"),
        ("user_info", "security_answer_hash", "VARCHAR(256)"),
        # User 加首次登录强制改密
        ("user_info", "must_change_password", "BOOLEAN DEFAULT 0"),
        # SortingResult toa_us → toa_s（单位从微秒改为秒）
        ("sorting_result", "toa_s", "FLOAT"),
        # Task 用户说明与运行时分析进度分离
        ("task_info", "analysis_state", "TEXT"),
        # User 加 token_version：用于改密/禁用账号后使历史 token 立即失效
        ("user_info", "token_version", "INTEGER NOT NULL DEFAULT 0"),
        # User 加 school：学校归属，用于分校算法参数权限
        ("user_info", "school", "VARCHAR(32)"),
        # EmitterInfo 加 created_by：目标库写权限按归属控制
        ("emitter_info", "created_by", "VARCHAR(64)"),
    ]
    table_names = set(inspector.get_table_names())
    existing_columns: dict[str, set[str]] = {}
    for table_name, _column_name, _column_def in pending_columns:
        if table_name in table_names:
            existing_columns[table_name] = {col["name"] for col in inspector.get_columns(table_name)}

    with target.begin() as conn:
        for table_name, column_name, column_def in pending_columns:
            if table_name not in table_names:
                continue  # 表还没建（create_all 会建）
            if column_name in existing_columns.get(table_name, set()):
                continue
            try:
                conn.execute(text(f'ALTER TABLE "{table_name}" ADD COLUMN "{column_name}" {column_def}'))
            except Exception:
                # 多 worker 可能已由另一进程完成；只有确认列已经存在时才忽略。
                current_columns = {col["name"] for col in inspect(target).get_columns(table_name)}
                if column_name in current_columns:
                    continue
                logger.exception("轻量迁移失败：%s.%s", table_name, column_name)
                raise


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    _lightweight_migrations()
    try:
        yield
    finally:
        if settings.DATABASE_URL.startswith("sqlite"):
            try:
                from app.services.sqlite_maintenance import checkpoint_application_database

                checkpoint_application_database(mode="PASSIVE")
            except Exception:
                logger.exception("SQLite shutdown checkpoint failed")


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    lifespan=lifespan,
)

# 速率限制异常处理
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# CORS — 从 Settings 读取来源列表
cors_origins = [o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    # FastAPI 抛出的 HTTPException 已有对应 handler，这里只兜底真正的 500。
    from fastapi import HTTPException as _FastAPIHTTPException
    if isinstance(exc, _FastAPIHTTPException):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    request_id = uuid.uuid4().hex[:12]
    # 服务端记录 request_id 与堆栈，前端返回同一 request_id，便于据 ID 追溯。
    logger.exception(
        "[request_id=%s] unhandled exception %s: %s %s",
        request_id, type(exc).__name__, request.method, request.url.path,
    )
    # 响应体用 {"detail": ...} 结构，与 4xx 错误一致：
    # 前端 handleApiError 只读 response.data.detail，结构统一才能正确显示。
    # 同时附带 request_id 字段，便于用户/运维反馈后据 ID 查日志。
    if settings.DEBUG:
        # 开发环境：把异常类型和消息直接显示，便于定位
        detail = f"[{request_id}] {type(exc).__name__}: {exc}"
    else:
        # 生产环境：不泄露内部细节，但带 request_id 供用户上报
        detail = f"服务端内部错误（编号 {request_id}，请联系管理员并提供此编号）"
    return JSONResponse(
        status_code=500,
        content={"detail": detail, "request_id": request_id},
    )


# 注册路由
app.include_router(auth.router)
app.include_router(tasks.router)
app.include_router(data.router)
app.include_router(analysis.router)
app.include_router(results.router)
app.include_router(emitters.router)
app.include_router(reports.router)
app.include_router(admin.router)
app.include_router(storage_admin.router)
app.include_router(lab.router)
app.include_router(algorithms.router)
app.include_router(validation_legacy.router)
app.include_router(radar_library.router)
app.include_router(recognition_training.router)
app.include_router(ws.router)

# ── 生产模式：挂载前端静态文件 ──
_FRONTEND_DIST = Path(__file__).resolve().parents[1] / "static"
if _FRONTEND_DIST.exists() and _FRONTEND_DIST.is_dir():
    from fastapi.staticfiles import StaticFiles
    app.mount("/assets", StaticFiles(directory=str(_FRONTEND_DIST / "assets")), name="assets")
    # SPA fallback: 非 /api 非 /ws 路由返回 index.html
    _INDEX_HTML = (_FRONTEND_DIST / "index.html").read_text(encoding="utf-8")
    @app.get("/{full_path:path}")
    async def spa_fallback(full_path: str):
        from fastapi.responses import HTMLResponse
        return HTMLResponse(content=_INDEX_HTML, status_code=200)


@app.get("/api", response_model=None)
def root():
    return {"name": settings.APP_NAME, "version": "1.3.0"}


def custom_openapi():
    """补全 OpenAPI 错误响应文档，方便 Postman 导入后看到完整请求/响应契约。"""
    if app.openapi_schema:
        return app.openapi_schema

    schema = get_openapi(
        title=settings.APP_NAME,
        version="1.0.0",
        routes=app.routes,
    )
    components = schema.setdefault("components", {}).setdefault("schemas", {})

    from app.schemas.common import DetailErrorResponse, RequestIdErrorResponse, RootResponse

    components.setdefault("DetailErrorResponse", DetailErrorResponse.model_json_schema())
    components.setdefault("RequestIdErrorResponse", RequestIdErrorResponse.model_json_schema())
    components.setdefault("RootResponse", RootResponse.model_json_schema())

    json_content = lambda ref: {"application/json": {"schema": {"$ref": ref}}}
    common_error_responses = {
        "400": {"description": "业务参数错误", "content": json_content("#/components/schemas/DetailErrorResponse")},
        "401": {"description": "未认证或登录态无效", "content": json_content("#/components/schemas/DetailErrorResponse")},
        "403": {"description": "权限不足", "content": json_content("#/components/schemas/DetailErrorResponse")},
        "404": {"description": "资源不存在", "content": json_content("#/components/schemas/DetailErrorResponse")},
        "409": {"description": "业务状态冲突", "content": json_content("#/components/schemas/DetailErrorResponse")},
        "413": {"description": "上传文件过大", "content": json_content("#/components/schemas/DetailErrorResponse")},
        "500": {"description": "服务端内部错误，响应包含 request_id", "content": json_content("#/components/schemas/RequestIdErrorResponse")},
    }

    for path, path_item in schema.get("paths", {}).items():
        if not path.startswith("/api"):
            continue
        for method, operation in path_item.items():
            if method not in {"get", "post", "put", "delete", "patch"}:
                continue
            responses = operation.setdefault("responses", {})
            for code, payload in common_error_responses.items():
                responses.setdefault(code, payload)

    # root 接口没有显式 response_model，这里补文档 schema，不改变运行时返回。
    root_op = schema.get("paths", {}).get("/api", {}).get("get")
    if root_op:
        root_op.setdefault("responses", {}).setdefault("200", {}).setdefault("content", {}).setdefault(
            "application/json", {"schema": {"$ref": "#/components/schemas/RootResponse"}}
        )

    app.openapi_schema = schema
    return app.openapi_schema


app.openapi = custom_openapi
