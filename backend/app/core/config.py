"""应用配置 — 从 .env 文件和环境变量加载。

安全约定：
- JWT_SECRET / SECRET_KEY 不得使用 "change-me" 等占位默认值。
  生产环境必须通过 .env 或环境变量显式提供（至少 32 字符）。
- 下方 DEV_JWT_SECRET 仅供首次启动时未配置密钥的开发场景使用，
  settings 初始化时会校验并给出明确告警。
"""

import os
import secrets
import sys
import warnings
from pathlib import Path
from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings

BASE_DIR = Path(__file__).resolve().parent.parent.parent

# 开发兜底密钥：仅当 .env 与环境变量都未提供 JWT_SECRET 时使用。
# 进程每次启动重新生成，意味着开发环境下重启后所有旧 token 失效（可接受）。
# 生产环境务必在 .env 中固定 JWT_SECRET。
_DEV_JWT_SECRET = secrets.token_urlsafe(48)
_DEV_SECRET_KEY = secrets.token_urlsafe(48)


def default_data_root() -> Path:
    """Return the platform data directory, always outside the source tree."""
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA")
        base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
        return (base / "PDWRecon").resolve()
    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg_data_home).expanduser() if xdg_data_home else Path.home() / ".local" / "share"
    return (base / "pdw-recon").resolve()


def default_algorithm_root() -> Path:
    if getattr(sys, "frozen", False):
        return (Path(sys.executable).resolve().parent / "algorithm-pack" / "algorithms").resolve()
    return (BASE_DIR.parent / "algorithms").resolve()


def find_gtk_bin_dir() -> str | None:
    """探测 Windows 上 GTK3-Runtime 的 bin 目录（不在主进程加载，仅给子进程用）。

    重要：不要在主进程启动时把 GTK 路径加进 PATH——weasyprint 一旦在主进程
    被 import，pango 字体扫描会拖垮整个 uvicorn 进程（GTK 3.24 在新版 Win 上
    的已知 bug：failed to allocate N bytes）。所以这里只返回路径，由
    reports.py 在调起子进程时设置到子进程的 env 中。
    """
    if os.name != "nt":
        return None
    candidate_dirs = [
        r"C:\Program Files\GTK3-Runtime Win64\bin",
        r"C:\Program Files (x86)\GTK3-Runtime Win64\bin",
        r"C:\GTK3-Runtime Win64\bin",
        r"C:\GTK\bin",
    ]
    for candidate in candidate_dirs:
        if Path(candidate).is_dir() and Path(candidate, "libpango-1.0-0.dll").exists():
            return candidate
    return None


def _strip_gtk_from_main_path() -> None:
    """Windows：如果系统 PATH 里有 GTK3-Runtime，从主进程剥离它。

    原因：GTK DLL 在 PATH 中时，pango 后台字体扫描会触发 UWP 应用字体崩溃
    （glib: failed to allocate N bytes），即使主进程从不 import weasyprint
    ／pango。只有子进程才需要 GTK（通过 reports.py 的 child_env 单独注入）。
    """
    if os.name != "nt":
        return
    gtk_bin = find_gtk_bin_dir()
    if not gtk_bin:
        return
    current = os.environ.get("PATH", "")
    if gtk_bin not in current:
        return
    # 把 GTK bin 从 PATH 里去掉
    cleaned = [p for p in current.split(os.pathsep) if p.strip().lower() != gtk_bin.lower()]
    os.environ["PATH"] = os.pathsep.join(cleaned)


_strip_gtk_from_main_path()


class Settings(BaseSettings):
    APP_NAME: str = "无源侦察数据分析系统"
    DEBUG: bool = False
    SECRET_KEY: str = _DEV_SECRET_KEY

    DATA_ROOT: str = str(default_data_root())
    ALGORITHM_ROOT: str = str(default_algorithm_root())
    DATABASE_URL: str = ""
    REDIS_URL: str = "redis://localhost:6379/0"

    JWT_SECRET: str = _DEV_JWT_SECRET
    JWT_EXPIRE_SECONDS: int = 3600
    JWT_REFRESH_EXPIRE_SECONDS: int = 604800

    STORAGE_ROOT: str = ""

    # ── 算法运行 ──
    ALGORITHM_TIMEOUT_SECONDS: int = 1800
    ALGORITHM_MAX_CONCURRENT: int = 4
    LAB_ALGORITHM_TIMEOUT_SECONDS: int = 1800
    MAX_LAB_TIMEOUT_SECONDS: int = 3600

    # ── 数据文件 ──
    MAX_FILE_SIZE_BYTES: int = 2 * 1024 * 1024 * 1024  # 2 GB
    CHUNK_SIZE_BYTES: int = 5 * 1024 * 1024  # 5 MB
    MAX_CHART_POINTS: int = 50_000
    DEFAULT_CHART_WINDOW_US: float = 20_000.0

    # ── 运行数据保留策略 ──
    LAB_RUN_RETENTION_DAYS: int = 14
    LAB_RUN_KEEP_PER_USER: int = 8
    LAB_RUN_MAX_TOTAL_BYTES: int = 20 * 1024 * 1024 * 1024
    SORTED_RESULT_RETENTION_DAYS: int = 30
    VALIDATION_RETENTION_DAYS: int = 30
    STORAGE_CLEANUP_DRY_RUN_DEFAULT: bool = True

    # ── 密码策略 ──
    PASSWORD_MIN_LENGTH: int = 8

    # ── Cookie 安全 ──
    COOKIE_SECURE: bool = False  # 生产环境应设为 True（HTTPS）
    COOKIE_SAMESITE: str = "lax"
    COOKIE_DOMAIN: str = ""

    # ── CORS ──
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    # ── 速率限制 ──
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_LOGIN_PER_MINUTE: str = "5/minute"

    @field_validator("DEBUG", mode="before")
    @classmethod
    def parse_debug(cls, value):
        if isinstance(value, str) and value.lower() in {"false", "0", "off", "no", "release", "prod", "production"}:
            return False
        return bool(value)

    @field_validator("ALGORITHM_ROOT", mode="after")
    @classmethod
    def resolve_algorithm_root(cls, value: str) -> str:
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = BASE_DIR.parent / path
        return str(path.resolve())

    @model_validator(mode="after")
    def resolve_runtime_paths(self):
        """Derive mutable storage from DATA_ROOT while honoring legacy overrides."""
        data_root = Path(self.DATA_ROOT).expanduser()
        if not data_root.is_absolute():
            data_root = BASE_DIR / data_root
        data_root = data_root.resolve()
        self.DATA_ROOT = str(data_root)

        if self.STORAGE_ROOT:
            storage_root = Path(self.STORAGE_ROOT).expanduser()
            if not storage_root.is_absolute():
                storage_root = BASE_DIR / storage_root
            storage_root = storage_root.resolve()
        else:
            storage_root = (data_root / "storage").resolve()
        self.STORAGE_ROOT = str(storage_root)

        if not self.DATABASE_URL:
            database_path = (storage_root / "pdw_recon.db").resolve()
            self.DATABASE_URL = f"sqlite:///{database_path.as_posix()}"
        return self

    model_config = {"env_file": BASE_DIR / ".env", "env_file_encoding": "utf-8"}


def build_settings(**values) -> Settings:
    """Build settings from process environment without loading backend/.env."""
    return Settings(_env_file=None, **values)


settings = Settings()

# 启动期安全告警：检测到弱密钥时明确告知，但允许开发场景继续运行。
_insecure_defaults = {"change-me", "dev-jwt-secret-change", "dev-secret-change-in-production", ""}
if settings.JWT_SECRET in _insecure_defaults:
    warnings.warn(
        "JWT_SECRET 仍是占位值，存在 token 被伪造的风险。请在 backend/.env 中设置一个 "
        "至少 32 字符的随机字符串（例如 secrets.token_urlsafe(48)）。",
        RuntimeWarning,
        stacklevel=2,
    )
if settings.SECRET_KEY in _insecure_defaults:
    warnings.warn(
        "SECRET_KEY 仍是占位值。请在 backend/.env 中设置一个随机字符串。",
        RuntimeWarning,
        stacklevel=2,
    )
