"""分析任务模型。"""

from datetime import datetime, timezone
from sqlalchemy import Column, String, DateTime, Text
from app.models.base import BaseModel, gen_id


class Task(BaseModel):
    __tablename__ = "task_info"

    task_id = Column(String(64), primary_key=True, default=lambda: gen_id("TASK"))
    task_name = Column(String(256), nullable=False)
    task_time = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    data_source = Column(String(256))
    task_area = Column(String(256))
    description = Column(Text)
    analysis_state = Column(Text)
    status = Column(String(32), nullable=False, default="created", index=True)
    # created -> data_imported -> preprocessing -> analyzing -> completed / failed
    created_by = Column(String(64))
    archived_at = Column(DateTime(timezone=True))
