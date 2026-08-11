"""分选结果与识别结果模型。"""

from sqlalchemy import Column, Integer, String, Float, Boolean, Text
from app.models.base import BaseModel, gen_id


class SortingResult(BaseModel):
    __tablename__ = "sorting_result"

    result_id = Column(String(64), primary_key=True, default=lambda: gen_id("SR"))
    task_id = Column(String(64), nullable=False, index=True)
    run_id = Column(String(64), nullable=False)
    pulse_index = Column(Integer)
    toa_s = Column(Float)
    rf_MHz = Column(Float)
    pw_us = Column(Float)
    pa_dBm = Column(Float)
    doa_deg = Column(Float)
    emitter_cluster_id = Column(String(64), index=True)
    confidence = Column(Float)
    is_confirmed = Column(Boolean, default=False)
    confirmed_by = Column(String(64))
    remark = Column(Text)


class RecognitionResult(BaseModel):
    __tablename__ = "recognition_result"

    result_id = Column(String(64), primary_key=True, default=lambda: gen_id("RR"))
    task_id = Column(String(64), nullable=False, index=True)
    run_id = Column(String(64), nullable=False)
    emitter_cluster_id = Column(String(64), index=True)
    predicted_radar_id = Column(Integer)
    canonical_name = Column(String(256))
    display_name = Column(String(256))
    platform_type = Column(String(32))
    is_unknown = Column(Boolean, nullable=False, default=False)
    raw_class_index = Column(Integer)
    raw_algorithm_label = Column(String(256))
    radar_library_version = Column(Integer)
    mapping_status = Column(String(32))
    algorithm_id = Column(String(64))
    emitter_type = Column(String(128))
    radar_type = Column(String(128))
    work_mode = Column(String(128))
    frequency_range_MHz = Column(String(128))  # JSON "[min,max]"
    pw_range_us = Column(String(128))
    pri_feature = Column(String(128))
    doa_range_deg = Column(String(128))
    confidence = Column(Float)
    matched_target_id = Column(String(64))
    is_confirmed = Column(Boolean, default=False)
    confirmed_by = Column(String(64))
    remark = Column(Text)
