"""辐射源/目标 Schema。"""

from typing import Optional
from datetime import datetime
from pydantic import BaseModel


class EmitterCreate(BaseModel):
    emitter_name: str
    emitter_type: Optional[str] = None
    radar_type: Optional[str] = None
    platform_type: Optional[str] = None
    work_mode: Optional[str] = None
    frequency_range_MHz: Optional[str] = None
    pw_range_us: Optional[str] = None
    pri_feature: Optional[str] = None
    doa_range_deg: Optional[str] = None
    description: Optional[str] = None


class EmitterUpdate(BaseModel):
    emitter_name: Optional[str] = None
    emitter_type: Optional[str] = None
    radar_type: Optional[str] = None
    platform_type: Optional[str] = None
    is_confirmed_target: Optional[bool] = None
    description: Optional[str] = None


class EmitterResponse(BaseModel):
    emitter_id: str
    emitter_name: str
    emitter_type: Optional[str]
    radar_type: Optional[str]
    platform_type: Optional[str]
    work_mode: Optional[str]
    frequency_range_MHz: Optional[str]
    pw_range_us: Optional[str]
    pri_feature: Optional[str]
    doa_range_deg: Optional[str]
    is_confirmed_target: bool
    first_seen_at: Optional[datetime]
    last_seen_at: Optional[datetime]
    appear_count: int
    description: Optional[str]
    created_at: datetime
    # 创建者 user_id（NULL 表示系统/历史数据，仅 admin 可改）
    created_by: Optional[str] = None
    # 当前用户是否能编辑/删除此目标（前端控制按钮显隐）
    can_manage: bool = False

    class Config:
        from_attributes = True


class EmitterDetailResponse(EmitterResponse):
    activity_history: list[dict] = []
    updated_at: Optional[datetime] = None


class EmitterDeleteResponse(BaseModel):
    message: str
    emitter_id: str
    deleted_activities: int
