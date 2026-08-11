"""分析任务 Schema。"""

from typing import Optional
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

# 字段长度上限与 DB 模型（task_info 表）的 VARCHAR 长度保持一致，
# 避免出现 schema 接受但 DB 截断 / 写入失败的脏数据。
TASK_NAME_MAX = 256
TASK_SHORT_TEXT_MAX = 256
TASK_DESCRIPTION_MAX = 2000


class TaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_name: Optional[str] = Field(default=None, max_length=TASK_NAME_MAX)
    task_time: Optional[datetime] = None
    data_source: Optional[str] = Field(default=None, max_length=TASK_SHORT_TEXT_MAX)
    task_area: Optional[str] = Field(default=None, max_length=TASK_SHORT_TEXT_MAX)
    description: Optional[str] = Field(default=None, max_length=TASK_DESCRIPTION_MAX)


class TaskUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_name: Optional[str] = Field(default=None, max_length=TASK_NAME_MAX)
    description: Optional[str] = Field(default=None, max_length=TASK_DESCRIPTION_MAX)
    data_source: Optional[str] = Field(default=None, max_length=TASK_SHORT_TEXT_MAX)
    task_area: Optional[str] = Field(default=None, max_length=TASK_SHORT_TEXT_MAX)
    archived: Optional[bool] = None


class DataSummary(BaseModel):
    total_pulses: Optional[int] = None
    emitter_count: Optional[int] = None
    target_count: Optional[int] = None


class TaskListItem(BaseModel):
    task_id: str
    task_name: str
    task_time: Optional[datetime]
    status: str
    data_summary: Optional[DataSummary] = None
    has_standard_file: bool = False
    created_by: Optional[str]
    created_at: datetime

    class Config:
        from_attributes = True


class TaskResponse(BaseModel):
    task_id: str
    task_name: str
    task_time: Optional[datetime]
    data_source: Optional[str]
    task_area: Optional[str]
    description: Optional[str]
    status: str
    data_summary: Optional[dict] = None
    analysis_summary: Optional[dict] = None
    has_standard_file: bool = False
    created_by: Optional[str]
    created_at: datetime
    updated_at: datetime
    archived_at: Optional[datetime]

    class Config:
        from_attributes = True


class TaskArchiveRequest(BaseModel):
    archive: bool = True


class TaskBatchDeleteRequest(BaseModel):
    task_ids: list[str] = Field(min_length=1, max_length=100)


class TaskSummaryResponse(BaseModel):
    total: int
    completed: int
    analyzing: int
    failed: int


class TaskDeleteCounts(BaseModel):
    sorting_results: int = 0
    recognition_results: int = 0
    target_activities: int = 0
    algorithm_runs: int = 0
    data_files: int = 0
    reports: int = 0
    targets: int = 0


class TaskDeleteResponse(BaseModel):
    message: str
    task_id: str
    deleted: TaskDeleteCounts


class TaskBatchDeleteResponse(BaseModel):
    message: str
    deleted_count: int
    deleted: TaskDeleteCounts
