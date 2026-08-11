"""操作日志模型。"""

from sqlalchemy import Column, String, Text
from app.models.base import BaseModel, gen_id


class OperationLog(BaseModel):
    __tablename__ = "operation_log"

    log_id = Column(String(64), primary_key=True, default=lambda: gen_id("LOG"))
    user_id = Column(String(64))
    action = Column(String(128))
    target_type = Column(String(64))
    target_id = Column(String(64))
    detail = Column(Text)
    ip_address = Column(String(64))
    # 新增字段（todo #5）：记录操作结果与变化，便于审计追溯。
    result = Column(String(32))        # success / failed / cancelled
    before_value = Column(Text)        # 修改前的值（JSON 字符串）
    after_value = Column(Text)         # 修改后的值（JSON 字符串）
    error_message = Column(Text)       # 失败时的错误信息
