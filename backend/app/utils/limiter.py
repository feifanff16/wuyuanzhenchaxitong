"""全局速率限制器 — 独立模块，避免 main.py ↔ auth.py 循环导入。"""

from pathlib import Path

from slowapi import Limiter
from slowapi.util import get_remote_address
from app.core.config import settings

_EMPTY_CONFIG = Path(__file__).with_name("slowapi.env")

limiter = Limiter(
    key_func=get_remote_address,
    enabled=settings.RATE_LIMIT_ENABLED,
    config_filename=str(_EMPTY_CONFIG),
)
