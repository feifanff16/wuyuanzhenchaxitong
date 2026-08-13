"""Schemas for recognition model training."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class TrainingBaseModel(BaseModel):
    model_config = ConfigDict(protected_namespaces=())


class RecognitionTrainingJobCreate(TrainingBaseModel):
    job_name: str = Field(default="识别模型训练任务", min_length=1, max_length=256)
    algorithm_id: str = Field(default="zhongshan_recognition_v1", min_length=1, max_length=64)
    model_name: str = Field(default="recognition_model", min_length=1, max_length=128)
    params: dict[str, Any] = Field(default_factory=dict)


class RecognitionTrainingJobItem(TrainingBaseModel):
    job_id: str
    job_name: str
    algorithm_id: str
    model_name: str
    status: str
    params: dict[str, Any]
    metrics: dict[str, Any] | None = None
    progress: int = 0
    error_message: str | None = None
    dataset_file_count: int = 0
    train_file_count: int = 0
    test_file_count: int = 0
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class RecognitionTrainingJobResponse(TrainingBaseModel):
    job: RecognitionTrainingJobItem


class RecognitionTrainingListResponse(TrainingBaseModel):
    jobs: list[RecognitionTrainingJobItem]


class RecognitionTrainingUploadResponse(TrainingBaseModel):
    job_id: str
    dataset_type: str
    uploaded_files: list[str]
    dataset_file_count: int


class RecognitionTrainingStartResponse(TrainingBaseModel):
    job_id: str
    status: str
    message: str


class RecognitionModelSaveRequest(TrainingBaseModel):
    mode: str = Field(pattern="^(clone_algorithm|overwrite_algorithm)$")
    algorithm_id: str | None = Field(default=None, max_length=64)
    algorithm_name: str | None = Field(default=None, max_length=128)


class RecognitionModelSaveResponse(TrainingBaseModel):
    message: str
    model: "RecognitionModelVersionItem"
    algorithm_id: str


class RecognitionTrainingLogsResponse(TrainingBaseModel):
    job_id: str
    log: str


class RecognitionModelVersionItem(TrainingBaseModel):
    model_id: str
    job_id: str
    algorithm_id: str
    model_name: str
    version: str
    model_path: str
    metrics: dict[str, Any] | None = None
    is_active: bool
    created_at: datetime | None = None


class RecognitionModelVersionListResponse(TrainingBaseModel):
    models: list[RecognitionModelVersionItem]
