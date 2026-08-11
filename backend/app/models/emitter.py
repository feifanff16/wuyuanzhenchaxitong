"""辐射源/目标模型 — 合并 emitter_info + target_info。"""

from sqlalchemy import Column, String, Boolean, Integer, DateTime, Text
from app.models.base import BaseModel, gen_id


class EmitterInfo(BaseModel):
    __tablename__ = "emitter_info"

    emitter_id = Column(String(64), primary_key=True, default=lambda: gen_id("EM"))
    emitter_name = Column(String(256))
    emitter_type = Column(String(128))
    radar_type = Column(String(128))
    platform_type = Column(String(128))
    work_mode = Column(String(128))
    frequency_range_MHz = Column(String(128))  # JSON
    pw_range_us = Column(String(128))
    pri_feature = Column(String(128))
    doa_range_deg = Column(String(128))
    first_seen_at = Column(DateTime(timezone=True))
    last_seen_at = Column(DateTime(timezone=True))
    appear_count = Column(Integer, default=0)
    is_confirmed_target = Column(Boolean, default=False)
    description = Column(Text)
    # 创建者 user_id。NULL 表示系统/历史数据（仅 admin 可改）。
    # 与 Task.created_by 一致，用于目标库的归属级写权限控制。
    created_by = Column(String(64), index=True)


class EmitterActivity(BaseModel):
    """目标历史活动记录。"""
    __tablename__ = "emitter_activity"

    activity_id = Column(String(64), primary_key=True, default=lambda: gen_id("ACT"))
    emitter_id = Column(String(64), nullable=False, index=True)
    task_id = Column(String(64), nullable=False)
    appear_time = Column(DateTime(timezone=True))
    frequency_range_MHz = Column(String(128))
    doa_range_deg = Column(String(128))
