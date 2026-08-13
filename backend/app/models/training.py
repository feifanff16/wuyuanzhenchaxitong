"""Recognition model training records."""

from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text

from app.models.base import BaseModel, gen_id


class RecognitionTrainingJob(BaseModel):
    __tablename__ = "recognition_training_job"

    job_id = Column(String(64), primary_key=True, default=lambda: gen_id("RTRAIN"))
    job_name = Column(String(256), nullable=False)
    algorithm_id = Column(String(64), nullable=False, index=True)
    model_name = Column(String(128), nullable=False)
    status = Column(String(32), nullable=False, default="created", index=True)
    params_json = Column(Text, nullable=False, default="{}")
    metrics_json = Column(Text)
    dataset_dir = Column(String(512))
    output_dir = Column(String(512))
    log_path = Column(String(512))
    error_message = Column(Text)
    progress = Column(Integer, nullable=False, default=0)
    created_by = Column(String(64), index=True)
    started_at = Column(DateTime(timezone=True))
    finished_at = Column(DateTime(timezone=True))


class RecognitionModelVersion(BaseModel):
    __tablename__ = "recognition_model_version"

    model_id = Column(String(64), primary_key=True, default=lambda: gen_id("RMODEL"))
    job_id = Column(String(64), nullable=False, index=True)
    algorithm_id = Column(String(64), nullable=False, index=True)
    model_name = Column(String(128), nullable=False)
    version = Column(String(64), nullable=False)
    model_path = Column(String(512), nullable=False)
    metrics_json = Column(Text)
    is_active = Column(Boolean, nullable=False, default=False, index=True)
    created_by = Column(String(64), index=True)
