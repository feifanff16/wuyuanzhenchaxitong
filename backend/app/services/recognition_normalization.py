"""Normalize recognition algorithm output against one immutable library version."""

from __future__ import annotations

import csv
import math
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from sqlalchemy.orm import Session

from app.models.radar_library import RadarLibraryVersion, RadarModelEntry
from app.services.radar_library import export_version_files, version_export_paths


class RecognitionNormalizationError(ValueError):
    """Raised when recognition output cannot be safely normalized."""


@dataclass(frozen=True)
class RadarLibraryBinding:
    version_id: str
    version_no: int
    labels_csv: Path


@dataclass(frozen=True)
class RecognitionNormalizationResult:
    output_file: Path
    raw_output_file: Path
    row_count: int
    mapped_count: int
    recognized_model_count: int
    unknown_count: int
    radar_library_version: int


INTERNAL_VERSION_ID = "_radar_library_version_id"
INTERNAL_VERSION_NO = "_radar_library_version"
INTERNAL_LABELS_CSV = "_radar_library_labels_csv"


STANDARD_FIELDS = [
    "emitter_cluster_id",
    "predicted_radar_id",
    "canonical_name",
    "display_name",
    "radar_type",
    "platform_type",
    "confidence",
    "is_unknown",
    "raw_class_index",
    "raw_algorithm_label",
    "radar_library_version",
    "mapping_status",
    "algorithm_id",
]

UNKNOWN_LABELS = {"", "unknown", "未知", "未识别", "unrecognized", "none", "null", "nan"}


def bind_published_radar_library(db: Session) -> RadarLibraryBinding:
    version = (
        db.query(RadarLibraryVersion)
        .filter(RadarLibraryVersion.status == "published")
        .order_by(RadarLibraryVersion.version_no.desc())
        .first()
    )
    if version is None:
        raise RecognitionNormalizationError("没有可用的已发布雷达型号库")

    paths = version_export_paths(version)
    if not paths["labels"].is_file():
        paths = export_version_files(db, version)
    return RadarLibraryBinding(
        version_id=version.version_id,
        version_no=int(version.version_no),
        labels_csv=paths["labels"].resolve(),
    )


def apply_radar_library_binding(
    params: dict[str, object] | None,
    binding: RadarLibraryBinding,
) -> dict[str, object]:
    bound = dict(params or {})
    bound[INTERNAL_VERSION_ID] = binding.version_id
    bound[INTERNAL_VERSION_NO] = binding.version_no
    bound[INTERNAL_LABELS_CSV] = str(binding.labels_csv)
    return bound


def radar_library_binding_from_params(params: dict[str, object]) -> RadarLibraryBinding:
    version_id = str(params.get(INTERNAL_VERSION_ID) or "").strip()
    labels_value = str(params.get(INTERNAL_LABELS_CSV) or "").strip()
    try:
        version_no = int(params.get(INTERNAL_VERSION_NO))
    except (TypeError, ValueError) as exc:
        raise RecognitionNormalizationError("识别运行缺少有效的型号库版本") from exc
    if not version_id or not labels_value:
        raise RecognitionNormalizationError("识别运行缺少型号库绑定参数")
    labels_csv = Path(labels_value).resolve()
    if not labels_csv.is_file():
        raise RecognitionNormalizationError(f"型号库标签文件不存在: {labels_csv}")
    return RadarLibraryBinding(version_id, version_no, labels_csv)


def _first_value(row: dict[str, str], names: Iterable[str]) -> str:
    for name in names:
        value = str(row.get(name, "") or "").strip()
        if value:
            return value
    return ""


def _parse_confidence(row: dict[str, str], row_number: int) -> str:
    raw = _first_value(row, ("confidence", "avg_confidence", "probability"))
    if not raw:
        return ""
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise RecognitionNormalizationError(
            f"第 {row_number} 行 confidence 不是合法数值"
        ) from exc
    if not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise RecognitionNormalizationError(
            f"第 {row_number} 行 confidence 必须在 0 到 1 之间"
        )
    return format(value, ".12g")


def _parse_radar_id(raw: str) -> int | None:
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    if not math.isfinite(value) or not value.is_integer():
        return None
    return int(value)


def _is_unknown_label(value: str) -> bool:
    return value.strip().lower() in UNKNOWN_LABELS


def _unique_name_match(
    label: str,
    canonical_matches: dict[str, list[RadarModelEntry]],
    display_matches: dict[str, list[RadarModelEntry]],
) -> tuple[RadarModelEntry | None, bool]:
    matches: dict[str, RadarModelEntry] = {}
    for model in canonical_matches.get(label, []) + display_matches.get(label, []):
        matches[model.entry_id] = model
    if len(matches) == 1:
        return next(iter(matches.values())), False
    return None, len(matches) > 1


def _formal_values(
    model: RadarModelEntry | None,
    *,
    status: str,
) -> dict[str, str]:
    expose_model = model is not None and status in {"mapped_by_id", "mapped_by_name", "disabled_model"}
    display_name = model.display_name if expose_model else ""
    return {
        "predicted_radar_id": str(model.radar_id) if expose_model else "",
        "canonical_name": model.canonical_name if expose_model else "",
        "display_name": display_name,
        "radar_type": display_name or "未知",
        "platform_type": model.platform_type if expose_model else "",
        "is_unknown": "false" if status in {"mapped_by_id", "mapped_by_name"} else "true",
        "mapping_status": status,
    }


def normalize_recognition_output(
    db: Session,
    csv_path: Path,
    algorithm_id: str,
    binding: RadarLibraryBinding,
) -> RecognitionNormalizationResult:
    source = Path(csv_path).resolve()
    if not source.is_file():
        raise RecognitionNormalizationError(f"识别结果文件不存在: {source}")

    version = db.query(RadarLibraryVersion).filter(
        RadarLibraryVersion.version_id == binding.version_id,
        RadarLibraryVersion.version_no == binding.version_no,
    ).one_or_none()
    if version is None:
        raise RecognitionNormalizationError("运行锁定的雷达型号库版本不存在")

    models = db.query(RadarModelEntry).filter(
        RadarModelEntry.version_id == binding.version_id
    ).order_by(RadarModelEntry.radar_id).all()
    if not models:
        raise RecognitionNormalizationError("运行锁定的雷达型号库为空")

    by_id = {model.radar_id: model for model in models}
    by_canonical: dict[str, list[RadarModelEntry]] = {}
    by_display: dict[str, list[RadarModelEntry]] = {}
    for model in models:
        by_canonical.setdefault(model.canonical_name.strip(), []).append(model)
        by_display.setdefault(model.display_name.strip(), []).append(model)

    with source.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise RecognitionNormalizationError("识别结果CSV缺少表头")
        original_fields = [str(name) for name in reader.fieldnames]
        original_rows = [dict(row) for row in reader]

    normalized_rows: list[dict[str, str]] = []
    for row_number, original in enumerate(original_rows, start=2):
        confidence = _parse_confidence(original, row_number)
        cluster_id = _first_value(original, ("emitter_cluster_id", "cluster_id", "emitter_id"))
        raw_id = _first_value(original, ("predicted_radar_id",))
        raw_label = _first_value(
            original,
            ("raw_algorithm_label", "canonical_name", "display_name", "radar_type", "predicted_model"),
        )
        raw_class_index = _first_value(original, ("raw_class_index", "class_index", "pred_label"))
        explicit_unknown = _first_value(original, ("is_unknown",)).lower() in {"1", "true", "yes"}

        model: RadarModelEntry | None = None
        status: str
        if explicit_unknown:
            status = "unknown_label"
        elif raw_id:
            radar_id = _parse_radar_id(raw_id)
            model = by_id.get(radar_id) if radar_id is not None else None
            if model is None:
                status = "invalid_mapping"
            elif raw_label and not _is_unknown_label(raw_label):
                label_model, ambiguous = _unique_name_match(raw_label, by_canonical, by_display)
                if ambiguous or label_model is None or label_model.radar_id != model.radar_id:
                    model = None
                    status = "invalid_mapping"
                else:
                    status = "mapped_by_id" if model.is_enabled else "disabled_model"
            else:
                status = "mapped_by_id" if model.is_enabled else "disabled_model"
        elif raw_label and not _is_unknown_label(raw_label):
            model, ambiguous = _unique_name_match(raw_label, by_canonical, by_display)
            if ambiguous:
                status = "invalid_mapping"
            elif model is None:
                status = "unknown_label"
            else:
                status = "mapped_by_name" if model.is_enabled else "disabled_model"
        else:
            status = "unknown_label"

        normalized = {
            "emitter_cluster_id": cluster_id,
            **_formal_values(model, status=status),
            "confidence": confidence,
            "raw_class_index": raw_class_index,
            "raw_algorithm_label": raw_label,
            "radar_library_version": str(binding.version_no),
            "algorithm_id": algorithm_id,
        }
        for key, value in original.items():
            if key not in normalized:
                normalized[key] = "" if value is None else str(value)
        normalized_rows.append(normalized)

    output_fields = STANDARD_FIELDS + [
        field for field in original_fields if field not in STANDARD_FIELDS
    ]
    raw_output = source.with_name("raw_recognition_result.csv")
    if raw_output == source:
        raw_output = source.with_name("raw_recognition_result.original.csv")
    temp_output = source.with_name(f".{source.name}.normalized.tmp")
    try:
        shutil.copy2(source, raw_output)
        with temp_output.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=output_fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(normalized_rows)
        temp_output.replace(source)
    except Exception as exc:
        if temp_output.exists():
            temp_output.unlink()
        raise RecognitionNormalizationError(f"写入标准识别结果失败: {exc}") from exc

    mapped_count = sum(
        row["mapping_status"] in {"mapped_by_id", "mapped_by_name"}
        for row in normalized_rows
    )
    recognized_model_count = len(
        {
            row["predicted_radar_id"]
            for row in normalized_rows
            if row["mapping_status"] in {"mapped_by_id", "mapped_by_name"}
            and row["predicted_radar_id"]
        }
    )
    return RecognitionNormalizationResult(
        output_file=source,
        raw_output_file=raw_output,
        row_count=len(normalized_rows),
        mapped_count=mapped_count,
        recognized_model_count=recognized_model_count,
        unknown_count=len(normalized_rows) - mapped_count,
        radar_library_version=binding.version_no,
    )
