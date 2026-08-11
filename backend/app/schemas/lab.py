"""实验室运行响应 Schema。"""

from typing import Any, Optional
from pydantic import BaseModel, Field


class LabCsvBlock(BaseModel):
    fields: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    toa_window: Optional[list[float]] = None


class LabScatterBlock(BaseModel):
    points: list[list[float]] = Field(default_factory=list)
    cluster_ids: list[str] = Field(default_factory=list)


class LabRunResponse(BaseModel):
    run_id: str
    algorithm_id: str
    algorithm_type: Optional[str] = None
    runtime: str = "python"
    status: str
    error: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    run_dir: str
    input_file: Optional[str] = None
    outputs: dict[str, Any] = Field(default_factory=dict)
    metrics: dict[str, Any] = Field(default_factory=dict)
    result: LabCsvBlock = Field(default_factory=LabCsvBlock)
    noise: LabCsvBlock = Field(default_factory=LabCsvBlock)
    clusters: list[dict[str, Any]] = Field(default_factory=list)
    totalRows: int = 0
    previewRows: int = 0
    preview: bool = False
    scatter: LabScatterBlock = Field(default_factory=LabScatterBlock)
    progress: dict[str, Any] = Field(default_factory=dict)
    remote: Optional[dict[str, Any]] = None
    archived_to: Optional[str] = None
    truth_enrichment: Optional[dict[str, Any]] = None
