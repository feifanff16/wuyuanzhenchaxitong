"""用户模型。"""

from sqlalchemy import Column, String, Boolean, Integer
from app.models.base import BaseModel, gen_id


class User(BaseModel):
    __tablename__ = "user_info"

    user_id = Column(String(64), primary_key=True, default=lambda: gen_id("U"))
    username = Column(String(64), unique=True, nullable=False, index=True)
    password_hash = Column(String(256), nullable=False)
    display_name = Column(String(128))
    role = Column(String(32), nullable=False, default="user")  # user / admin
    is_active = Column(Boolean, default=True)
    must_change_password = Column(Boolean, default=False)
    security_question = Column(String(256))
    security_answer_hash = Column(String(256))
    # token_version 用于使历史 token 失效：每次改密/禁用账号时递增。
    # 已签发的 JWT 携带签发时的版本，鉴权时与当前值比对，不符即视为过期。
    token_version = Column(Integer, nullable=False, default=0)
    # 学校归属：chengdian1 / chengdian2 / xidian / zhongshan / dongnan。
    # admin 与不归属任何学校的普通用户为 NULL。鉴权层据此判断能改哪些算法。
    school = Column(String(32), index=True)
