"""算法管理 Schema。"""

from typing import Any, Optional
from pydantic import BaseModel


class AlgorithmListItem(BaseModel):
    algorithm_id: str
    algorithm_name: str
    algorithm_type: str
    version: str
    enabled: bool
    is_default: bool
    description: Optional[str]
    runtime: Optional[str] = "python"
    agent_url: Optional[str] = None
    params: Optional[dict[str, Any]] = None
    param_schema: Optional[dict[str, dict[str, Any]]] = None
    run_count: Optional[int] = 0
    last_run_at: Optional[str] = None
    created_at: Optional[str] = None


class AlgorithmTestResponse(BaseModel):
    algorithm_id: str
    test_passed: bool
    output_valid: bool
    duration_s: float
    log: str


class AlgorithmEnableRequest(BaseModel):
    enabled: bool


class AlgorithmDefaultRequest(BaseModel):
    is_default: bool


class AlgorithmParamsUpdateRequest(BaseModel):
    params: dict[str, Any]


class RemoteAlgorithmRegisterRequest(BaseModel):
    algorithm_id: str
    algorithm_name: str
    algorithm_type: str
    agent_url: str
    remote_entry: Optional[str] = None
    version: str = "remote"
    description: Optional[str] = None
    params: dict[str, Any] = {}
    input_format: Optional[str] = "standard_pdw_csv"
    output_format: Optional[str] = None


class AlgorithmListResponse(BaseModel):
    algorithms: list[AlgorithmListItem]


class AlgorithmMutationResponse(BaseModel):
    message: str
    algorithm: AlgorithmListItem
