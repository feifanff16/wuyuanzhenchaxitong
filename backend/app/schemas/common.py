"""通用 Schema — 分页、错误响应。"""

from typing import Any, Generic, TypeVar, Optional
from pydantic import BaseModel

T = TypeVar("T")


class PaginationParams(BaseModel):
    page: int = 1
    page_size: int = 100


class PaginationInfo(BaseModel):
    page: int
    page_size: int
    total: int
    total_pages: int


class PaginatedResponse(BaseModel, Generic[T]):
    data: list[T]
    pagination: PaginationInfo


class ErrorDetail(BaseModel):
    code: str
    message: str
    detail: Optional[str] = None
    request_id: Optional[str] = None


class ErrorResponse(BaseModel):
    error: ErrorDetail


class MessageResponse(BaseModel):
    message: str


class DetailErrorResponse(BaseModel):
    detail: str


class RequestIdErrorResponse(BaseModel):
    detail: str
    request_id: str


class ValidationErrorItem(BaseModel):
    type: str
    loc: list[str | int]
    msg: str
    input: Optional[Any] = None


class ValidationErrorResponse(BaseModel):
    detail: list[ValidationErrorItem]


class AuditLogItem(BaseModel):
    time: str = ""
    created_at: str = ""
    level: str = "INFO"
    msg: str = ""
    action: str = ""
    target_type: str = ""
    target_id: str = ""
    target: str = ""
    user: str = ""
    user_id: str = ""
    result: str = "success"
    before_value: Optional[str] = None
    after_value: Optional[str] = None
    error_message: Optional[str] = None
    ip: str = ""
    source: str = "db"


class AuditLogsResponse(BaseModel):
    logs: list[AuditLogItem]
    pagination: PaginationInfo
    source: str


class UserIdMessageResponse(BaseModel):
    message: str
    user_id: str


class RootResponse(BaseModel):
    name: str
    version: str
