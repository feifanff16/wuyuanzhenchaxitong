"""版本化雷达型号库 ORM 模型。"""

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.models.base import BaseModel, gen_id


class RadarLibraryVersion(BaseModel):
    __tablename__ = "radar_library_version"

    version_id = Column(String(64), primary_key=True, default=lambda: gen_id("RLV"))
    version_no = Column(Integer, nullable=False, unique=True, index=True)
    status = Column(String(16), nullable=False, default="draft", index=True)
    source_filename = Column(String(256))
    source_path = Column(String(1024))
    source_sha256 = Column(String(64))
    source_row_count = Column(Integer, nullable=False, default=0)
    model_count = Column(Integer, nullable=False, default=0)
    created_by = Column(String(64), index=True)
    published_by = Column(String(64))
    published_at = Column(DateTime(timezone=True))

    models = relationship(
        "RadarModelEntry",
        back_populates="version",
        cascade="all, delete-orphan",
        order_by="RadarModelEntry.radar_id",
    )


class RadarModelEntry(BaseModel):
    __tablename__ = "radar_model_entry"
    __table_args__ = (
        UniqueConstraint("version_id", "radar_id", name="uq_radar_model_version_id"),
        UniqueConstraint("version_id", "canonical_name", name="uq_radar_model_version_name"),
    )

    entry_id = Column(String(64), primary_key=True, default=lambda: gen_id("RME"))
    version_id = Column(
        String(64),
        ForeignKey("radar_library_version.version_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    radar_id = Column(Integer, nullable=False, index=True)
    canonical_name = Column(String(256), nullable=False)
    display_name = Column(String(256), nullable=False)
    platform_type = Column(String(32), nullable=False, default="其他")
    model_no = Column(Integer)
    sample_count = Column(Integer, nullable=False, default=0)
    features = Column(JSON, nullable=False, default=dict)
    is_enabled = Column(Boolean, nullable=False, default=True)
    remark = Column(Text)

    version = relationship("RadarLibraryVersion", back_populates="models")
