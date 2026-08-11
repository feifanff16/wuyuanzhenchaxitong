"""雷达型号库的真值数据提取、版本管理和兼容导出。"""

from __future__ import annotations

import csv
import json
import math
import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.base import gen_id
from app.models.radar_library import RadarLibraryVersion, RadarModelEntry
from app.schemas.radar_library import RadarFeatures
from app.utils.digests import sha256_file


class RadarLibraryValidationError(ValueError):
    pass


class RadarLibraryConflictError(RuntimeError):
    pass


class RadarLibraryNotFoundError(LookupError):
    pass


@dataclass(frozen=True)
class ExtractedRadarModel:
    radar_id: int
    canonical_name: str
    platform_type: str
    model_no: int | None
    sample_count: int
    features: dict[str, dict[str, Any]]


@dataclass(frozen=True)
class RadarImportResult:
    row_count: int
    models: list[ExtractedRadarModel]


@dataclass(frozen=True)
class RadarLibrarySeedSnapshot:
    schema_version: int
    version_no: int
    source_filename: str
    source_sha256: str
    source_row_count: int
    models: list[ExtractedRadarModel]


FIELD_ALIASES = {
    "radar_id": ["RadarID", "radar_id", "emitter_id"],
    "model_name": ["dakd ID", "dzkdgl ID", "model", "radar_model_ref"],
    "toa": ["TOA", "toa_s", "toa_us"],
    "rf": ["CF", "RF", "rf_MHz", "rf"],
    "pw": ["PW", "pw_us", "pw"],
    "doa": ["DOA", "doa_deg", "doa"],
    "pa": ["PA", "pa_dBm", "pa"],
}
FEATURE_UNITS = {
    "rf_MHz": "MHz",
    "pw_us": "us",
    "doa_deg": "deg",
    "pa_dBm": "dBm",
    "pri_us": "us",
}
SUMMARY_FIELDS = [
    "radar_id", "model_key", "family", "family_cn", "radar_model_ref",
    "aoa_deg_start", "aoa_deg_end", "mode_count",
]
MODE_FIELDS = [
    "radar_id", "model_key", "family", "family_cn", "radar_model_ref",
    "mode_name", "mode_name_cn", "cf_type", "pw_type", "inter_pattern",
    "scan_pattern", "pri_s", "pri_values_s", "pw_s", "pw_values_s",
    "cf_hz", "cf_values_hz", "scan_period_s", "scan_extent_deg",
]
EXPECTED_INITIAL_MAPPING = {
    1: "DZKD-地基1", 2: "DZKD-地基2", 3: "DZKD-地基3",
    4: "DZKD-舰载1", 5: "DZKD-舰载2", 6: "DZKD-舰载3",
    7: "DZKD-舰载4", 8: "DZKD-舰载5", 9: "DZKD-舰载6",
    10: "DZKD-机载1", 11: "DZKD-机载2", 12: "DZKD-机载3",
    13: "DZKD-机载4", 14: "DZKD-机载5", 15: "DZKD-机载6",
    16: "DZKD-机载7", 17: "DZKD-地基4", 18: "DZKD-地基5",
    19: "DZKD-地基6",
}


def _resolve_columns(columns: Iterable[str]) -> dict[str, str]:
    actual = {str(column).strip().lower(): str(column) for column in columns}
    resolved: dict[str, str] = {}
    for key, aliases in FIELD_ALIASES.items():
        match = next((actual.get(alias.lower()) for alias in aliases if alias.lower() in actual), None)
        if match:
            resolved[key] = match
    missing = [key for key in FIELD_ALIASES if key not in resolved]
    if missing:
        raise RadarLibraryValidationError(f"缺少必需字段: {', '.join(missing)}")
    return resolved


def _stat_profile(values: np.ndarray) -> dict[str, Any]:
    clean = np.asarray(values, dtype=float)
    clean = clean[np.isfinite(clean)]
    if clean.size == 0:
        return {"min": None, "p05": None, "median": None, "p95": None, "max": None, "support": []}
    support = np.quantile(clean, np.linspace(0.05, 0.95, 8))
    return {
        "min": float(np.min(clean)),
        "p05": float(np.quantile(clean, 0.05)),
        "median": float(np.median(clean)),
        "p95": float(np.quantile(clean, 0.95)),
        "max": float(np.max(clean)),
        "support": [float(value) for value in support],
    }


def _platform_and_number(name: str) -> tuple[str, int | None]:
    platform = next((item for item in ("地基", "舰载", "机载") if item in name), "其他")
    stripped = name.rstrip()
    digits: list[str] = []
    for char in reversed(stripped):
        if not char.isdigit():
            break
        digits.append(char)
    number = int("".join(reversed(digits))) if digits else None
    return platform, number


def extract_radar_models(csv_path: Path) -> RadarImportResult:
    try:
        frame = pd.read_csv(csv_path, encoding="utf-8-sig")
    except Exception as exc:
        raise RadarLibraryValidationError(f"CSV 读取失败: {exc}") from exc
    if frame.empty:
        raise RadarLibraryValidationError("CSV 没有数据行")
    columns = _resolve_columns(frame.columns)

    numeric_keys = ("radar_id", "toa", "rf", "pw", "doa", "pa")
    numeric: dict[str, pd.Series] = {}
    for key in numeric_keys:
        converted = pd.to_numeric(frame[columns[key]], errors="coerce")
        if converted.isna().any() or not np.isfinite(converted.to_numpy(dtype=float)).all():
            raise RadarLibraryValidationError(f"字段 {columns[key]} 存在非法数值")
        numeric[key] = converted

    ids = numeric["radar_id"].to_numpy(dtype=float)
    if np.any(ids <= 0) or np.any(ids != np.floor(ids)):
        raise RadarLibraryValidationError("RadarID 必须为正整数")
    frame["_radar_id"] = ids.astype(int)
    frame["_model_name"] = frame[columns["model_name"]].astype(str).str.strip()
    if frame["_model_name"].eq("").any() or frame["_model_name"].str.lower().isin({"nan", "none", "null"}).any():
        raise RadarLibraryValidationError("型号名称不能为空")

    if (frame.groupby("_radar_id")["_model_name"].nunique() > 1).any():
        raise RadarLibraryValidationError("同一 RadarID 对应多个型号名称")
    if (frame.groupby("_model_name")["_radar_id"].nunique() > 1).any():
        raise RadarLibraryValidationError("同一型号名称对应多个 RadarID")

    toa = numeric["toa"].to_numpy(dtype=float)
    if columns["toa"].strip().lower() == "toa_us":
        toa = toa / 1_000_000.0
    frame["_toa_s"] = toa
    frame["_rf_MHz"] = numeric["rf"].to_numpy(dtype=float)
    frame["_pw_us"] = numeric["pw"].to_numpy(dtype=float)
    frame["_doa_deg"] = numeric["doa"].to_numpy(dtype=float)
    frame["_pa_dBm"] = numeric["pa"].to_numpy(dtype=float)

    models: list[ExtractedRadarModel] = []
    for radar_id, group in frame.groupby("_radar_id", sort=True):
        canonical_name = str(group["_model_name"].iloc[0])
        platform, model_no = _platform_and_number(canonical_name)
        sorted_toa = np.sort(group["_toa_s"].to_numpy(dtype=float))
        pri_us = np.diff(sorted_toa) * 1_000_000.0
        pri_us = pri_us[(pri_us > 0) & np.isfinite(pri_us)]
        models.append(ExtractedRadarModel(
            radar_id=int(radar_id),
            canonical_name=canonical_name,
            platform_type=platform,
            model_no=model_no,
            sample_count=int(len(group)),
            features={
                "rf_MHz": {"unit": FEATURE_UNITS["rf_MHz"], **_stat_profile(group["_rf_MHz"].to_numpy())},
                "pw_us": {"unit": FEATURE_UNITS["pw_us"], **_stat_profile(group["_pw_us"].to_numpy())},
                "doa_deg": {"unit": FEATURE_UNITS["doa_deg"], **_stat_profile(group["_doa_deg"].to_numpy())},
                "pa_dBm": {"unit": FEATURE_UNITS["pa_dBm"], **_stat_profile(group["_pa_dBm"].to_numpy())},
                "pri_us": {"unit": FEATURE_UNITS["pri_us"], **_stat_profile(pri_us)},
            },
        ))
    return RadarImportResult(row_count=int(len(frame)), models=models)


def _version_or_404(db: Session, version_id: str) -> RadarLibraryVersion:
    version = db.query(RadarLibraryVersion).filter(RadarLibraryVersion.version_id == version_id).first()
    if not version:
        raise RadarLibraryNotFoundError("型号库版本不存在")
    return version


def _ensure_no_draft(db: Session) -> None:
    if db.query(RadarLibraryVersion).filter(RadarLibraryVersion.status == "draft").first():
        raise RadarLibraryConflictError("当前已有未发布草稿，请先发布或放弃")


def _next_version_no(db: Session) -> int:
    return int(db.query(func.max(RadarLibraryVersion.version_no)).scalar() or 0) + 1


def create_draft_from_csv(db: Session, source_path: Path, created_by: str | None) -> RadarLibraryVersion:
    _ensure_no_draft(db)
    extracted = extract_radar_models(source_path)
    version_id = gen_id("RLV")
    import_dir = Path(settings.STORAGE_ROOT) / "radar_library" / "imports" / version_id
    import_dir.mkdir(parents=True, exist_ok=False)
    saved_source = import_dir / "source.csv"
    shutil.copyfile(source_path, saved_source)
    digest = sha256_file(saved_source)

    version = RadarLibraryVersion(
        version_id=version_id,
        version_no=_next_version_no(db),
        status="draft",
        source_filename=source_path.name,
        source_path=str(saved_source),
        source_sha256=digest,
        source_row_count=extracted.row_count,
        model_count=len(extracted.models),
        created_by=created_by,
    )
    db.add(version)
    for model in extracted.models:
        db.add(RadarModelEntry(
            version_id=version_id,
            radar_id=model.radar_id,
            canonical_name=model.canonical_name,
            display_name=model.canonical_name,
            platform_type=model.platform_type,
            model_no=model.model_no,
            sample_count=model.sample_count,
            features=model.features,
            is_enabled=True,
        ))
    db.commit()
    db.refresh(version)
    return version


def clone_current_to_draft(db: Session, created_by: str | None, source_version_id: str | None = None) -> RadarLibraryVersion:
    _ensure_no_draft(db)
    query = db.query(RadarLibraryVersion)
    if source_version_id:
        source = query.filter(RadarLibraryVersion.version_id == source_version_id).first()
    else:
        source = query.filter(RadarLibraryVersion.status == "published").first()
    if not source:
        raise RadarLibraryNotFoundError("没有可复制的已发布版本")
    version = RadarLibraryVersion(
        version_no=_next_version_no(db),
        status="draft",
        source_filename=source.source_filename,
        source_path=source.source_path,
        source_sha256=source.source_sha256,
        source_row_count=source.source_row_count,
        model_count=source.model_count,
        created_by=created_by,
    )
    db.add(version)
    db.flush()
    for model in source.models:
        db.add(RadarModelEntry(
            version_id=version.version_id,
            radar_id=model.radar_id,
            canonical_name=model.canonical_name,
            display_name=model.display_name,
            platform_type=model.platform_type,
            model_no=model.model_no,
            sample_count=model.sample_count,
            features=model.features,
            is_enabled=model.is_enabled,
            remark=model.remark,
        ))
    db.commit()
    db.refresh(version)
    return version


def require_draft(version: RadarLibraryVersion) -> None:
    if version.status != "draft":
        raise RadarLibraryConflictError("已发布或已归档版本不可修改")


def get_version(db: Session, version_id: str) -> RadarLibraryVersion:
    return _version_or_404(db, version_id)


def get_model(db: Session, version_id: str, radar_id: int) -> RadarModelEntry:
    model = db.query(RadarModelEntry).filter(
        RadarModelEntry.version_id == version_id,
        RadarModelEntry.radar_id == radar_id,
    ).first()
    if not model:
        raise RadarLibraryNotFoundError("雷达型号不存在")
    return model


def _pipe_support(profile: dict[str, Any], scale: float = 1.0) -> str:
    return "|".join(str(float(value) * scale) for value in (profile.get("support") or []))


def _scaled(value: Any, scale: float = 1.0) -> float | str:
    if value is None or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        return ""
    return float(value) * scale


def version_export_paths(version: RadarLibraryVersion) -> dict[str, Path]:
    export_dir = Path(settings.STORAGE_ROOT) / "radar_library" / "versions" / f"v{version.version_no}"
    return {
        "labels": export_dir / "radar_model_labels.csv",
        "summary": export_dir / "radar_library_summary.csv",
        "modes": export_dir / "radar_library_modes.csv",
    }


def export_version_files(db: Session, version: RadarLibraryVersion) -> dict[str, Path]:
    paths = version_export_paths(version)
    export_dir = paths["labels"].parent
    export_dir.mkdir(parents=True, exist_ok=True)
    models = db.query(RadarModelEntry).filter(
        RadarModelEntry.version_id == version.version_id
    ).order_by(RadarModelEntry.radar_id).all()

    labels_path = paths["labels"]
    with labels_path.open("w", encoding="utf-8", newline="") as handle:
        fields = ["radar_id", "canonical_name", "display_name", "platform_type", "model_no", "enabled", "library_version"]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for model in models:
            writer.writerow({
                "radar_id": model.radar_id,
                "canonical_name": model.canonical_name,
                "display_name": model.display_name,
                "platform_type": model.platform_type,
                "model_no": model.model_no if model.model_no is not None else "",
                "enabled": 1 if model.is_enabled else 0,
                "library_version": version.version_no,
            })

    summary_path = paths["summary"]
    with summary_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUMMARY_FIELDS)
        writer.writeheader()
        for model in models:
            doa = model.features.get("doa_deg", {})
            family = model.canonical_name.split("-", 1)[0]
            writer.writerow({
                "radar_id": model.radar_id,
                "model_key": f"radar_{model.radar_id}",
                "family": family,
                "family_cn": family,
                "radar_model_ref": model.canonical_name,
                "aoa_deg_start": _scaled(doa.get("min")),
                "aoa_deg_end": _scaled(doa.get("max")),
                "mode_count": 1,
            })

    modes_path = paths["modes"]
    with modes_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=MODE_FIELDS)
        writer.writeheader()
        for model in models:
            rf = model.features.get("rf_MHz", {})
            pw = model.features.get("pw_us", {})
            pri = model.features.get("pri_us", {})
            doa = model.features.get("doa_deg", {})
            family = model.canonical_name.split("-", 1)[0]
            writer.writerow({
                "radar_id": model.radar_id,
                "model_key": f"radar_{model.radar_id}",
                "family": family,
                "family_cn": family,
                "radar_model_ref": model.canonical_name,
                "mode_name": "mode_1",
                "mode_name_cn": "默认模式",
                "cf_type": "fixed",
                "pw_type": "fixed",
                "inter_pattern": "unknown",
                "scan_pattern": "sector",
                "pri_s": _scaled(pri.get("median"), 1 / 1_000_000.0),
                "pri_values_s": _pipe_support(pri, 1 / 1_000_000.0),
                "pw_s": _scaled(pw.get("median"), 1 / 1_000_000.0),
                "pw_values_s": _pipe_support(pw, 1 / 1_000_000.0),
                "cf_hz": _scaled(rf.get("median"), 1_000_000.0),
                "cf_values_hz": _pipe_support(rf, 1_000_000.0),
                "scan_period_s": "",
                "scan_extent_deg": (
                    float(doa["max"]) - float(doa["min"])
                    if doa.get("max") is not None and doa.get("min") is not None else ""
                ),
            })
    return {"labels": labels_path, "summary": summary_path, "modes": modes_path}


def publish_version(db: Session, version_id: str, published_by: str | None) -> RadarLibraryVersion:
    version = _version_or_404(db, version_id)
    require_draft(version)
    model_count = db.query(RadarModelEntry).filter(RadarModelEntry.version_id == version_id).count()
    if model_count == 0:
        raise RadarLibraryValidationError("空型号库不能发布")
    export_version_files(db, version)
    db.query(RadarLibraryVersion).filter(
        RadarLibraryVersion.status == "published",
        RadarLibraryVersion.version_id != version_id,
    ).update({RadarLibraryVersion.status: "archived"}, synchronize_session=False)
    version.status = "published"
    version.model_count = model_count
    version.published_by = published_by
    version.published_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(version)
    return version


def ensure_initial_radar_library(
    db: Session,
    source_path: Path,
    *,
    require_reference_mapping: bool = False,
) -> RadarLibraryVersion:
    """空库时从真值数据生成并发布 v1；重复调用保持幂等。"""
    existing = db.query(RadarLibraryVersion).order_by(
        RadarLibraryVersion.version_no.desc()
    ).first()
    if existing:
        return existing
    if require_reference_mapping:
        extracted = extract_radar_models(source_path)
        mapping = {model.radar_id: model.canonical_name for model in extracted.models}
        if mapping != EXPECTED_INITIAL_MAPPING:
            raise RadarLibraryValidationError(
                "初始真值数据的 1-19 型号映射与冻结基线不一致"
            )
    draft = create_draft_from_csv(db, source_path, created_by=None)
    return publish_version(db, draft.version_id, published_by=None)


def load_seed_snapshot(snapshot_path: Path) -> RadarLibrarySeedSnapshot:
    """读取并严格校验可随源码分发的紧凑型号库种子。"""
    try:
        payload = json.loads(snapshot_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RadarLibraryValidationError(f"型号库种子读取失败: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        raise RadarLibraryValidationError("型号库种子 schema_version 必须为 1")
    if payload.get("version_no") != 1:
        raise RadarLibraryValidationError("初始型号库种子 version_no 必须为 1")
    source_filename = str(payload.get("source_filename") or "").strip()
    source_sha256 = str(payload.get("source_sha256") or "").strip().lower()
    source_row_count = payload.get("source_row_count")
    if not source_filename:
        raise RadarLibraryValidationError("型号库种子缺少 source_filename")
    if not re.fullmatch(r"[0-9a-f]{64}", source_sha256):
        raise RadarLibraryValidationError("型号库种子 source_sha256 非法")
    if not isinstance(source_row_count, int) or source_row_count <= 0:
        raise RadarLibraryValidationError("型号库种子 source_row_count 必须为正整数")
    raw_models = payload.get("models")
    if not isinstance(raw_models, list) or not raw_models:
        raise RadarLibraryValidationError("型号库种子没有型号记录")

    models: list[ExtractedRadarModel] = []
    for raw in raw_models:
        if not isinstance(raw, dict):
            raise RadarLibraryValidationError("型号库种子型号记录格式非法")
        try:
            radar_id = int(raw["radar_id"])
            canonical_name = str(raw["canonical_name"]).strip()
            platform_type = str(raw["platform_type"]).strip()
            model_no = int(raw["model_no"]) if raw.get("model_no") is not None else None
            sample_count = int(raw["sample_count"])
            features = RadarFeatures.model_validate(raw["features"]).model_dump()
        except Exception as exc:
            raise RadarLibraryValidationError(f"型号库种子型号记录非法: {exc}") from exc
        if radar_id <= 0 or not canonical_name or sample_count <= 0:
            raise RadarLibraryValidationError("型号库种子的 RadarID、名称和样本数必须有效")
        models.append(ExtractedRadarModel(
            radar_id=radar_id,
            canonical_name=canonical_name,
            platform_type=platform_type or "其他",
            model_no=model_no,
            sample_count=sample_count,
            features=features,
        ))

    models.sort(key=lambda item: item.radar_id)
    mapping = {model.radar_id: model.canonical_name for model in models}
    if mapping != EXPECTED_INITIAL_MAPPING:
        raise RadarLibraryValidationError("型号库种子的 1-19 型号映射与冻结基线不一致")
    if len(mapping) != len(models):
        raise RadarLibraryValidationError("型号库种子存在重复 RadarID")
    if len({model.canonical_name for model in models}) != len(models):
        raise RadarLibraryValidationError("型号库种子存在重复正式标签")
    if sum(model.sample_count for model in models) != source_row_count:
        raise RadarLibraryValidationError("型号库种子样本数合计与源数据行数不一致")
    return RadarLibrarySeedSnapshot(
        schema_version=1,
        version_no=1,
        source_filename=source_filename,
        source_sha256=source_sha256,
        source_row_count=source_row_count,
        models=models,
    )


def ensure_initial_radar_library_from_snapshot(
    db: Session,
    snapshot_path: Path,
) -> RadarLibraryVersion:
    """空库时从紧凑快照重建并发布 v1；已有版本时保持幂等。"""
    existing = db.query(RadarLibraryVersion).order_by(
        RadarLibraryVersion.version_no.desc()
    ).first()
    if existing:
        return existing
    snapshot = load_seed_snapshot(snapshot_path)
    version_id = gen_id("RLV")
    import_dir = Path(settings.STORAGE_ROOT) / "radar_library" / "imports" / version_id
    import_dir.mkdir(parents=True, exist_ok=False)
    saved_snapshot = import_dir / "seed_snapshot.json"
    shutil.copyfile(snapshot_path, saved_snapshot)
    version = RadarLibraryVersion(
        version_id=version_id,
        version_no=snapshot.version_no,
        status="draft",
        source_filename=snapshot.source_filename,
        source_path=str(saved_snapshot),
        source_sha256=snapshot.source_sha256,
        source_row_count=snapshot.source_row_count,
        model_count=len(snapshot.models),
    )
    db.add(version)
    for model in snapshot.models:
        db.add(RadarModelEntry(
            version_id=version_id,
            radar_id=model.radar_id,
            canonical_name=model.canonical_name,
            display_name=model.canonical_name,
            platform_type=model.platform_type,
            model_no=model.model_no,
            sample_count=model.sample_count,
            features=model.features,
            is_enabled=True,
        ))
    db.commit()
    return publish_version(db, version_id, published_by=None)
