"""快报记录模型。"""

from sqlalchemy import Column, String, DateTime
from app.models.base import BaseModel, gen_id


class ReportRecord(BaseModel):
    __tablename__ = "report_record"

    report_id = Column(String(64), primary_key=True, default=lambda: gen_id("REPORT"))
    task_id = Column(String(64), nullable=False, index=True)
    template_id = Column(String(64))
    report_name = Column(String(256))
    report_path = Column(String(512))
    generated_by = Column(String(64))
    generated_at = Column(DateTime(timezone=True))
    status = Column(String(32), default="pending")
