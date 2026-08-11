"""结果相关 Schema。"""

from typing import Optional
from datetime import datetime
from pydantic import BaseModel, Field


class SortingResultItem(BaseModel):
    result_id: str
    task_id: str
    run_id: str
    pulse_index: int
    toa_s: float
    rf_MHz: float
    pw_us: float
    pa_dBm: float
    doa_deg: float
    emitter_cluster_id: str
    confidence: float
    is_confirmed: bool
    confirmed_by: Optional[str] = None
    remark: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class RecognitionResultItem(BaseModel):
    result_id: str
    task_id: str
    run_id: str
    emitter_cluster_id: Optional[str] = None
    predicted_radar_id: Optional[int] = None
    canonical_name: Optional[str] = None
    display_name: Optional[str] = None
    platform_type: Optional[str] = None
    is_unknown: bool = False
    raw_class_index: Optional[int] = None
    raw_algorithm_label: Optional[str] = None
    radar_library_version: Optional[int] = None
    mapping_status: Optional[str] = None
    algorithm_id: Optional[str] = None
    emitter_type: Optional[str] = None
    radar_type: Optional[str] = None
    work_mode: Optional[str] = None
    frequency_range_MHz: Optional[str] = None
    pw_range_us: Optional[str] = None
    pri_feature: Optional[str] = None
    doa_range_deg: Optional[str] = None
    confidence: Optional[float] = None
    matched_target_id: Optional[str]
    presence: str = "无"
    group_count: int = 0
    pulse_count: int = 0
    pulse_ratio: float = 0.0
    matched_group_ids: list[int] = Field(default_factory=list)
    is_confirmed: bool
    confirmed_by: Optional[str]
    remark: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class TargetMatchItem(BaseModel):
    emitter_cluster_id: str
    matched_emitter_id: Optional[str]
    matched_name: Optional[str]
    similarity: float
    match_dimensions: dict
    history_appear_count: int
    last_seen_at: Optional[str]
    is_new_target: bool
    suggestion: Optional[str]


class ConfirmRequest(BaseModel):
    confirmed: bool
    remark: Optional[str] = None


class BatchConfirmRequest(BaseModel):
    result_ids: list[str]
    confirmed: bool


class RemarkUpdate(BaseModel):
    remark: str


class TargetMatchesResponse(BaseModel):
    matches: list[TargetMatchItem]


class ResultConfirmResponse(BaseModel):
    message: str


class BatchConfirmResponse(BaseModel):
    confirmed_count: int
    failed_ids: list[str]


class RemarkResponse(BaseModel):
    message: str
    result_id: str
    remark: str
