"""分析相关 Schema。"""

from typing import Optional
from pydantic import BaseModel


class AnalysisRunRequest(BaseModel):
    algorithm_ids: Optional[dict[str, str]] = None
    params: Optional[dict[str, dict]] = None


class AnalysisStep(BaseModel):
    name: str
    status: str
    duration_s: Optional[float] = None


class AnalysisStatusResponse(BaseModel):
    task_id: str
    status: str
    current_step: Optional[str]
    percent: int
    steps: list[AnalysisStep]
    started_at: Optional[str]
    elapsed_s: Optional[float]


class AnalysisLogResponse(BaseModel):
    logs: list[dict]


class ChartDataResponse(BaseModel):
    charts: dict[str, dict]


class AnalysisAlgorithmItem(BaseModel):
    algorithm_id: str
    algorithm_name: str
    algorithm_type: str
    version: str
    entry: str
    path: str
    params: dict
    is_active: bool
    description: Optional[str] = None


class AnalysisAlgorithmsResponse(BaseModel):
    active: dict[str, Optional[str]]
    algorithms: list[AnalysisAlgorithmItem]


class AnalysisRunStartedResponse(BaseModel):
    task_id: str
    status: str
    message: str
    ws_channel: str


class AnalysisCancelResponse(BaseModel):
    task_id: str
    status: str
    message: str
