"""认证与安全 — JWT 生成/验证、密码哈希、密码策略校验。"""

from datetime import datetime, timedelta, timezone
from typing import Optional
from jose import jwt, JWTError
from passlib.context import CryptContext

from app.core.config import settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def validate_password_policy(password: str) -> None:
    """统一密码策略校验：长度 ≥ PASSWORD_MIN_LENGTH 且需同时含字母和数字。

    所有写口令的入口（自助改密、管理员建号、管理员重置密码）都应调用本函数，
    避免出现"自助改密强、管理员建号弱"的策略不一致（DEPLOY v1.1 已声明该策略）。

    不合规则抛出 ValueError，调用方负责转换为合适的 HTTP 错误响应。
    """
    if not isinstance(password, str) or len(password) < settings.PASSWORD_MIN_LENGTH:
        raise ValueError(f"密码长度至少 {settings.PASSWORD_MIN_LENGTH} 位，且需包含字母和数字")
    has_letter = any(c.isalpha() for c in password)
    has_digit = any(c.isdigit() for c in password)
    if not has_letter or not has_digit:
        raise ValueError("密码必须同时包含字母和数字")


def create_access_token(user_id: str, role: str, token_version: int = 0) -> str:
    expire = datetime.now(timezone.utc) + timedelta(seconds=settings.JWT_EXPIRE_SECONDS)
    payload = {"sub": user_id, "role": role, "exp": expire, "type": "access", "tv": token_version}
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=ALGORITHM)


def create_refresh_token(user_id: str, token_version: int = 0) -> str:
    expire = datetime.now(timezone.utc) + timedelta(seconds=settings.JWT_REFRESH_EXPIRE_SECONDS)
    payload = {"sub": user_id, "exp": expire, "type": "refresh", "tv": token_version}
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=ALGORITHM)


def decode_token(token: str) -> Optional[dict]:
    try:
        return jwt.decode(token, settings.JWT_SECRET, algorithms=[ALGORITHM])
    except JWTError:
        return None
