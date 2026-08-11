"""雷达型号库 API Schema。"""

from datetime import datetime
import math
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RadarFeatureProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit: str = Field(min_length=1, max_length=16)
    min: Optional[float] = Field(default=None, allow_inf_nan=False)
    p05: Optional[float] = Field(default=None, allow_inf_nan=False)
    median: Optional[float] = Field(default=None, allow_inf_nan=False)
    p95: Optional[float] = Field(default=None, allow_inf_nan=False)
    max: Optional[float] = Field(default=None, allow_inf_nan=False)
    support: list[float] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_profile(self):
        statistics = [self.min, self.p05, self.median, self.p95, self.max]
        if any(not math.isfinite(value) for value in self.support):
            raise ValueError("分位支撑点必须为有限数值")
        if all(value is None for value in statistics):
            if self.support:
                raise ValueError("空统计特征不能包含分位支撑点")
            return self
        if any(value is None for value in statistics):
            raise ValueError("统计特征必须同时提供 min、p05、median、p95、max")
        if statistics != sorted(statistics):
            raise ValueError("统计特征必须满足 min <= p05 <= median <= p95 <= max")
        if len(self.support) != 8:
            raise ValueError("统计特征必须包含8个分位支撑点")
        if self.support != sorted(self.support):
            raise ValueError("分位支撑点必须按升序排列")
        if self.support[0] < self.min or self.support[-1] > self.max:
            raise ValueError("分位支撑点必须位于最小值和最大值之间")
        return self


class RadarFeatures(BaseModel):
    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    rf_MHz: RadarFeatureProfile
    pw_us: RadarFeatureProfile
    doa_deg: RadarFeatureProfile
    pa_dBm: RadarFeatureProfile
    pri_us: RadarFeatureProfile

    @model_validator(mode="after")
    def validate_units(self):
        expected_units = {
            "rf_MHz": "MHz",
            "pw_us": "us",
            "doa_deg": "deg",
            "pa_dBm": "dBm",
            "pri_us": "us",
        }
        for name, expected in expected_units.items():
            if getattr(self, name).unit != expected:
                raise ValueError(f"{name} 的单位必须为 {expected}")
        return self


class RadarLibraryVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())

    version_id: str
    version_no: int
    status: str
    source_filename: Optional[str] = None
    source_path: Optional[str] = None
    source_sha256: Optional[str] = None
    source_row_count: int
    model_count: int
    created_by: Optional[str] = None
    published_by: Optional[str] = None
    created_at: datetime
    published_at: Optional[datetime] = None


class RadarModelResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())

    entry_id: str
    version_id: str
    radar_id: int
    canonical_name: str
    display_name: str
    platform_type: str
    model_no: Optional[int] = None
    sample_count: int
    features: RadarFeatures
    is_enabled: bool
    remark: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class RadarModelCreate(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    radar_id: int = Field(gt=0)
    canonical_name: str = Field(min_length=1, max_length=256)
    display_name: Optional[str] = Field(default=None, max_length=256)
    platform_type: str = Field(default="其他", max_length=32)
    model_no: Optional[int] = Field(default=None, ge=0)
    sample_count: int = Field(default=0, ge=0)
    features: RadarFeatures
    is_enabled: bool = True
    remark: Optional[str] = None


class RadarModelUpdate(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    canonical_name: Optional[str] = Field(default=None, min_length=1, max_length=256)
    display_name: Optional[str] = Field(default=None, min_length=1, max_length=256)
    platform_type: Optional[str] = Field(default=None, max_length=32)
    model_no: Optional[int] = Field(default=None, ge=0)
    sample_count: Optional[int] = Field(default=None, ge=0)
    features: Optional[RadarFeatures] = None
    is_enabled: Optional[bool] = None
    remark: Optional[str] = None


class DraftCreateRequest(BaseModel):
    source_version_id: Optional[str] = None
