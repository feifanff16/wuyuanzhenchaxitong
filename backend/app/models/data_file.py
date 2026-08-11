"""数据文件模型。"""

from sqlalchemy import Column, String, Integer, Text
from app.models.base import BaseModel, gen_id


class DataFile(BaseModel):
    __tablename__ = "data_file"

    file_id = Column(String(64), primary_key=True, default=lambda: gen_id("FILE"))
    task_id = Column(String(64), nullable=False, index=True)
    file_name = Column(String(256))
    file_type = Column(String(32))
    file_path = Column(String(512))
    file_size = Column(Integer)
    record_count = Column(Integer)
    field_mapping = Column(Text)  # JSON string
    import_status = Column(String(32), default="pending")
