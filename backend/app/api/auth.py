"""认证 API — 登录、刷新 Token、登出、修改个人信息。

Token 通过 httpOnly Cookie 返回（防 XSS），同时保留响应体中的 token 字段
以便非浏览器客户端使用。
"""

import base64
import json

from fastapi import APIRouter, Body, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from starlette.responses import Response
from sqlalchemy.orm import Session
from pathlib import Path
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.core.database import get_db
from app.core.config import settings
from app.core.security import hash_password, verify_password, create_access_token, create_refresh_token, decode_token, validate_password_policy
from app.core.auth import get_current_user
from app.models.user import User
from app.models.log import OperationLog
from app.schemas.user import (
    UserLogin, TokenResponse, UserInfo, PasswordChangeRequest,
    ProfileUpdateRequest, RefreshRequest,
)
from app.schemas.common import MessageResponse
from app.utils.limiter import limiter

router = APIRouter(prefix="/api/auth", tags=["认证"])


_LOGIN_PRIVATE_KEY = None


def _get_login_private_key():
    """Load or create the RSA key used for login password transport."""
    global _LOGIN_PRIVATE_KEY
    if _LOGIN_PRIVATE_KEY is not None:
        return _LOGIN_PRIVATE_KEY

    key_path = Path(settings.STORAGE_ROOT) / "auth" / "login_rsa_private.pem"
    try:
        if key_path.exists():
            _LOGIN_PRIVATE_KEY = serialization.load_pem_private_key(
                key_path.read_bytes(),
                password=None,
            )
            return _LOGIN_PRIVATE_KEY
        key_path.parent.mkdir(parents=True, exist_ok=True)
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        key_path.write_bytes(
            private_key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.PKCS8,
                encryption_algorithm=serialization.NoEncryption(),
            )
        )
        try:
            key_path.chmod(0o600)
        except OSError:
            pass
        _LOGIN_PRIVATE_KEY = private_key
        return _LOGIN_PRIVATE_KEY
    except Exception:
        # If the runtime storage is temporarily unavailable, keep the service
        # usable with an in-memory key for the current process.
        _LOGIN_PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        return _LOGIN_PRIVATE_KEY


def _public_key_pem() -> str:
    return _get_login_private_key().public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")


def _decrypt_password_ciphertext(ciphertext_b64: str) -> str:
    try:
        ciphertext = base64.b64decode(ciphertext_b64, validate=True)
        plaintext = _get_login_private_key().decrypt(
            ciphertext,
            padding.OAEP(
                mgf=padding.MGF1(algorithm=hashes.SHA256()),
                algorithm=hashes.SHA256(),
                label=None,
            ),
        )
        return plaintext.decode("utf-8")
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="密码密文无效") from exc


@router.get("/public-key")
def public_key():
    return {"algorithm": "RSA-OAEP-256", "public_key_pem": _public_key_pem()}


def _set_token_cookies(response: Response, access_token: str, refresh_token: str) -> None:
    """在响应中设置 httpOnly Cookie。"""
    cookie_kwargs = dict(
        httponly=True,
        samesite=settings.COOKIE_SAMESITE,
        secure=settings.COOKIE_SECURE,
        path="/",
    )
    if settings.COOKIE_DOMAIN:
        cookie_kwargs["domain"] = settings.COOKIE_DOMAIN

    response.set_cookie(
        key="access_token",
        value=access_token,
        max_age=settings.JWT_EXPIRE_SECONDS,
        **cookie_kwargs,
    )
    response.set_cookie(
        key="refresh_token",
        value=refresh_token,
        max_age=settings.JWT_REFRESH_EXPIRE_SECONDS,
        **cookie_kwargs,
    )


def _clear_token_cookies(response: Response) -> None:
    """清除认证 Cookie。"""
    cookie_kwargs = dict(
        httponly=True,
        samesite=settings.COOKIE_SAMESITE,
        secure=settings.COOKIE_SECURE,
        path="/",
    )
    if settings.COOKIE_DOMAIN:
        cookie_kwargs["domain"] = settings.COOKIE_DOMAIN

    response.delete_cookie("access_token", **cookie_kwargs)
    response.delete_cookie("refresh_token", **cookie_kwargs)


@router.post("/login", response_model=TokenResponse)
@limiter.limit(settings.RATE_LIMIT_LOGIN_PER_MINUTE)
def login(data: UserLogin, request: Request, db: Session = Depends(get_db)):
    password = (
        _decrypt_password_ciphertext(data.password_ciphertext)
        if data.password_ciphertext
        else data.password
    )
    if not password:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="缺少密码")
    user = db.query(User).filter(User.username == data.username).first()
    if not user or not verify_password(password, user.password_hash):
        _append_auth_log(
            db, user.user_id if user else None, data.username, "login_failed",
            request=request, error_message="用户名或密码错误",
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户名或密码错误")
    if not user.is_active:
        _append_auth_log(
            db, user.user_id, user.username, "login_disabled",
            request=request, error_message="账号已停用",
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="账号已停用")

    _append_auth_log(db, user.user_id, user.username, "login_success", request=request)
    access_token = create_access_token(user.user_id, user.role, user.token_version or 0)
    refresh_token = create_refresh_token(user.user_id, user.token_version or 0)

    content = TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=settings.JWT_EXPIRE_SECONDS,
        user=UserInfo.model_validate(user),
    ).model_dump()

    resp = JSONResponse(content=content)
    _set_token_cookies(resp, access_token, refresh_token)
    return resp


@router.post("/refresh", response_model=TokenResponse)
def refresh(
    request: Request,
    data: RefreshRequest | None = Body(default=None),
    db: Session = Depends(get_db),
):
    refresh_token = data.refresh_token if data and data.refresh_token else None
    if not refresh_token and not request.headers.get("X-Auth-Tab"):
        refresh_token = request.cookies.get("refresh_token")
    if not refresh_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="未提供刷新令牌")

    payload = decode_token(refresh_token)
    if not payload or payload.get("type") != "refresh":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="刷新令牌无效或已过期")

    user = db.query(User).filter(User.user_id == payload["sub"]).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户不存在或已禁用")
    # refresh 也校验 token_version：改密后旧 refresh_token 不能换新 access_token
    if int(payload.get("tv", 0)) != int(user.token_version or 0):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="登录态已失效，请重新登录")

    new_access = create_access_token(user.user_id, user.role, user.token_version or 0)
    new_refresh = create_refresh_token(user.user_id, user.token_version or 0)

    content = TokenResponse(
        access_token=new_access,
        refresh_token=new_refresh,
        expires_in=settings.JWT_EXPIRE_SECONDS,
        user=UserInfo.model_validate(user),
    ).model_dump()

    resp = JSONResponse(content=content)
    _set_token_cookies(resp, new_access, new_refresh)
    return resp


@router.post("/logout", response_model=MessageResponse)
def logout(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """登出：清除认证 Cookie。"""
    _append_auth_log(db, user.user_id, user.username, "logout", request=request)
    resp = JSONResponse(content={"message": "已登出"})
    _clear_token_cookies(resp)
    return resp


@router.get("/me", response_model=UserInfo)
def get_me(user: User = Depends(get_current_user)):
    return UserInfo.model_validate(user)


@router.put("/profile", response_model=UserInfo)
def update_profile(
    data: ProfileUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """用户自助修改个人信息（目前仅支持显示名）。"""
    before = {"display_name": user.display_name}
    if data.display_name is not None:
        user.display_name = data.display_name.strip() or None
    after = {"display_name": user.display_name}
    _append_auth_log(
        db, user.user_id, user.username, "update_profile",
        request=request,
        before_value=json.dumps(before, ensure_ascii=False),
        after_value=json.dumps(after, ensure_ascii=False),
        commit=False,
    )
    db.commit()
    return UserInfo.model_validate(user)


@router.put("/password", response_model=MessageResponse)
def change_password(
    data: PasswordChangeRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        validate_password_policy(data.new_password)
        if not verify_password(data.old_password, user.password_hash):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="旧密码不正确")
    except ValueError as exc:
        _append_auth_log(
            db, user.user_id, user.username, "change_password",
            request=request, result="failed", error_message=str(exc),
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except HTTPException as exc:
        _append_auth_log(
            db, user.user_id, user.username, "change_password",
            request=request, result="failed", error_message=str(exc.detail),
        )
        raise
    before = {"must_change_password": bool(user.must_change_password), "token_version": int(user.token_version or 0)}
    user.password_hash = hash_password(data.new_password)
    user.must_change_password = False
    # 递增 token_version：改密后所有旧 access_token / refresh_token 立即失效。
    user.token_version = int(user.token_version or 0) + 1
    new_token_version = user.token_version
    _append_auth_log(
        db, user.user_id, user.username, "change_password",
        request=request,
        before_value=json.dumps(before),
        after_value=json.dumps({"must_change_password": False, "token_version": new_token_version}),
        commit=False,
    )
    db.commit()
    # 重新签发当前会话的 token（携带新版本），通过 Cookie 写回，调用方无需重新登录。
    resp = JSONResponse(content={"message": "密码已修改"})
    _set_token_cookies(
        resp,
        create_access_token(user.user_id, user.role, new_token_version),
        create_refresh_token(user.user_id, new_token_version),
    )
    return resp


def _append_auth_log(
    db: Session,
    user_id: str | None,
    username: str,
    action: str,
    *,
    request: Request | None = None,
    result: str | None = None,
    before_value: str | None = None,
    after_value: str | None = None,
    error_message: str | None = None,
    commit: bool = True,
) -> None:
    """记录普通用户的认证操作日志（登录成功/失败、改密、改资料）。"""
    try:
        db.add(OperationLog(
            user_id=user_id or "",
            action=action,
            target_type="auth",
            target_id=username,
            detail=f"用户 {username} {action}",
            ip_address=request.client.host if request and request.client else "",
            result=result or ("failed" if action in {"login_failed", "login_disabled"} else "success"),
            before_value=before_value,
            after_value=after_value,
            error_message=error_message,
        ))
        if commit:
            db.commit()
    except Exception:
        if hasattr(db, "rollback"):
            db.rollback()
        # 日志插入失败不应阻塞主流程（登录/改密/改资料等）
        import logging
        _log = logging.getLogger(__name__)
        _log.warning("认证日志写入失败（已回滚）：user=%s action=%s", username, action, exc_info=True)
