"""用户相关 Schema。"""

from typing import Optional
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

# 用户名/显示名长度上限，与 user_info 表的 VARCHAR 长度对齐。
USERNAME_MAX = 64
DISPLAY_NAME_MAX = 128
SCHOOL_MAX = 32


class UserLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str
    password: Optional[str] = None
    password_ciphertext: Optional[str] = None


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: "UserInfo"


class RefreshRequest(BaseModel):
    refresh_token: str


class UserInfo(BaseModel):
    user_id: str
    username: str
    role: str
    display_name: Optional[str] = None
    # 学校归属：chengdian1/chengdian2/xidian/zhongshan/dongnan，admin 或无归属用户为 None
    school: Optional[str] = None

    class Config:
        from_attributes = True


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(max_length=USERNAME_MAX)
    password: str
    display_name: Optional[str] = Field(default=None, max_length=DISPLAY_NAME_MAX)
    role: str = "user"
    school: Optional[str] = Field(default=None, max_length=SCHOOL_MAX)


class UserUpdate(BaseModel):
    display_name: Optional[str] = None
    role: Optional[str] = None
    is_active: Optional[bool] = None
    school: Optional[str] = Field(default=None, max_length=SCHOOL_MAX)


class UserPasswordUpdate(BaseModel):
    password: str


class PasswordChangeRequest(BaseModel):
    old_password: str
    new_password: str


class ProfileUpdateRequest(BaseModel):
    """用户自助修改个人信息。"""
    model_config = ConfigDict(extra="forbid")
    display_name: Optional[str] = Field(default=None, max_length=DISPLAY_NAME_MAX)


class UserResponse(BaseModel):
    user_id: str
    username: str
    role: str
    display_name: Optional[str] = None
    school: Optional[str] = None
    is_active: bool
    created_at: datetime

    class Config:
        from_attributes = True
