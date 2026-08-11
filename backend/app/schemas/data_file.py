"""数据文件 Schema。"""

from typing import Any, Optional

from pydantic import BaseModel, Field


class UploadInitRequest(BaseModel):
    file_name: str
    file_size: int
    file_md5: Optional[str] = None


class UploadInitResponse(BaseModel):
    upload_id: str
    chunk_size: int = 5 * 1024 * 1024
    total_chunks: int
    uploaded_chunks: list[int] = []


class ChunkResponse(BaseModel):
    index: int
    uploaded: bool
    uploaded_chunks: list[int]
    progress_percent: float


class UploadCompleteResponse(BaseModel):
    upload_id: str
    status: str
    task_id: str
    file_name: str
    file_type: str
    file_size: int
    record_count: int
    fields: list[str]
    field_mapping: dict[str, Optional[str]]


class FieldMappingUpdate(BaseModel):
    mapping: dict[str, Optional[str]]


class DataPreviewResponse(BaseModel):
    data: list[dict]
    pagination: dict
    fields: list[dict]
    mapped_fields: dict[str, Optional[str]]


class DataStatisticsResponse(BaseModel):
    task_id: str
    total_pulses: int
    valid_pulses: int
    abnormal_pulses: int
    time_span_s: list[float]
    avg_pulse_density_per_s: Optional[float] = None
    rf_range_MHz: list[float]
    pw_range_us: list[float]
    pa_range_dBm: list[float]
    doa_range_deg: list[float]
    missing_fields: list[str]
    duplicate_count: int
    quality_score: Optional[float] = None


class ChartMetaResponse(BaseModel):
    view_mode: str
    batch_index: Optional[int] = None
    batch_size: int
    total_batches: int
    start_offset: Optional[int] = None
    end_offset: Optional[int] = None
    has_previous: bool
    has_next: bool
    matched_points: int
    total_in_dataset: int
    toa_min: Optional[float] = None
    toa_max: Optional[float] = None
    toa_global_min: Optional[float] = None
    toa_global_max: Optional[float] = None
    truncated: bool
    candidate_points: Optional[int] = None
    requested_toa_min: Optional[float] = None
    requested_toa_max: Optional[float] = None


class ChartDataResponse(BaseModel):
    rf_toa: list[list[float]] = Field(default_factory=list)
    pw_toa: list[list[float]] = Field(default_factory=list)
    pa_toa: list[list[float]] = Field(default_factory=list)
    doa_toa: list[list[float]] = Field(default_factory=list)
    rf_pw: list[list[float]] = Field(default_factory=list)
    rf_doa: list[list[float]] = Field(default_factory=list)
    dtoa_pri: list[list[float]] = Field(default_factory=list)
    meta: ChartMetaResponse


class DataFilterResponse(BaseModel):
    task_id: str
    active_file: str
    record_count: int
    message: str


class DataFilterClearResponse(BaseModel):
    task_id: str
    message: str


class DataFieldMappingResponse(BaseModel):
    mapping: dict[str, Optional[str]]


class QuickImportSampleResponse(BaseModel):
    message: str
    task_id: str
    file: str
