"""算法信息与运行记录模型。"""

from sqlalchemy import Column, String, Boolean, DateTime, Text
from app.models.base import BaseModel, gen_id


class AlgorithmInfo(BaseModel):
    """合并了原 algorithm_version + algorithm_param_template。"""
    __tablename__ = "algorithm_info"

    algorithm_id = Column(String(64), primary_key=True)
    algorithm_name = Column(String(128), nullable=False)
    algorithm_type = Column(String(32), nullable=False)  # sorting / recognition
    version = Column(String(32), nullable=False)
    entry_point = Column(String(128))
    input_format = Column(String(64))
    output_format = Column(String(64))
    default_config = Column(Text)  # YAML
    param_template = Column(Text)  # JSON
    enabled = Column(Boolean, default=True)
    is_default = Column(Boolean, default=False)
    description = Column(Text)
    plugin_path = Column(String(256))


class AlgorithmRunRecord(BaseModel):
    __tablename__ = "algorithm_run_record"

    run_id = Column(String(64), primary_key=True, default=lambda: gen_id("RUN"))
    task_id = Column(String(64), nullable=False, index=True)
    algorithm_id = Column(String(64), nullable=False)
    algorithm_version = Column(String(32))
    algorithm_type = Column(String(32))
    param_template_id = Column(String(64))
    input_file_path = Column(String(512))
    output_file_path = Column(String(512))
    status = Column(String(32), default="pending")  # pending / running / success / failed
    start_time = Column(DateTime(timezone=True))
    end_time = Column(DateTime(timezone=True))
    log_path = Column(String(512))
    error_message = Column(Text)
