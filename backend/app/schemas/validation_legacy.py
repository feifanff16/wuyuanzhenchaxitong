"""旧验证兼容接口 Schema。"""

from typing import Any, Optional

from pydantic import BaseModel, Field


class LegacyUploadResponse(BaseModel):
    success: bool
    path: str
    pulseCount: int


class LegacyCleanResponse(BaseModel):
    success: bool
    clean_data: list[dict[str, Any]] = Field(default_factory=list)
    noise_data: list[dict[str, Any]] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)


class LegacySortResponse(BaseModel):
    success: bool
    data: list[dict[str, Any]] = Field(default_factory=list)
    clusters: list[dict[str, Any]] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    labelMap: dict[str, Any] = Field(default_factory=dict)
    preview: bool = False
    totalRows: int = 0
    previewRows: int = 0
    algorithm_id: Optional[str] = None
    run_id: Optional[str] = None
    params: dict[str, Any] = Field(default_factory=dict)


class LegacyRecognizeResponse(BaseModel):
    success: bool
    data: list[dict[str, Any]] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
