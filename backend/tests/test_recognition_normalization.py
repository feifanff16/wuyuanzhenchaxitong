from __future__ import annotations

import csv
from pathlib import Path

import pytest

from app.models.radar_library import RadarLibraryVersion, RadarModelEntry
from app.services.radar_library import export_version_files


def _published_library(db_session) -> RadarLibraryVersion:
    version = RadarLibraryVersion(
        version_id="RLV_TEST_V1",
        version_no=1,
        status="published",
        source_filename="truth.csv",
        source_row_count=30,
        model_count=3,
    )
    db_session.add(version)
    db_session.add_all(
        [
            RadarModelEntry(
                version_id=version.version_id,
                radar_id=1,
                canonical_name="DZKD-地基1",
                display_name="地基一型",
                platform_type="地基",
                model_no=1,
                sample_count=10,
                features={},
                is_enabled=True,
            ),
            RadarModelEntry(
                version_id=version.version_id,
                radar_id=4,
                canonical_name="DZKD-舰载1",
                display_name="舰载一型",
                platform_type="舰载",
                model_no=1,
                sample_count=10,
                features={},
                is_enabled=True,
            ),
            RadarModelEntry(
                version_id=version.version_id,
                radar_id=10,
                canonical_name="DZKD-机载1",
                display_name="机载一型",
                platform_type="机载",
                model_no=1,
                sample_count=10,
                features={},
                is_enabled=False,
            ),
        ]
    )
    db_session.commit()
    export_version_files(db_session, version)
    return version


def _write_csv(path: Path, rows: list[dict[str, object]]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def _read_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def test_binds_current_published_library_and_normalizes_verified_id(
    db_session,
    tmp_path: Path,
):
    from app.services.recognition_normalization import (
        bind_published_radar_library,
        normalize_recognition_output,
    )

    version = _published_library(db_session)
    source = _write_csv(
        tmp_path / "recognition_result.csv",
        [{
            "emitter_cluster_id": "EC_004",
            "predicted_radar_id": 4,
            "radar_type": "DZKD-舰载1",
            "confidence": 0.96,
            "algorithm_note": "kept",
        }],
    )

    binding = bind_published_radar_library(db_session)
    result = normalize_recognition_output(
        db_session,
        source,
        "chengdian2_recognition_v1",
        binding,
    )

    assert binding.version_id == version.version_id
    assert binding.version_no == 1
    assert binding.labels_csv.name == "radar_model_labels.csv"
    assert result.output_file == source
    assert result.raw_output_file == tmp_path / "raw_recognition_result.csv"
    assert result.mapped_count == 1
    row = _read_rows(source)[0]
    assert row["predicted_radar_id"] == "4"
    assert row["canonical_name"] == "DZKD-舰载1"
    assert row["display_name"] == "舰载一型"
    assert row["platform_type"] == "舰载"
    assert row["radar_type"] == "舰载一型"
    assert row["mapping_status"] == "mapped_by_id"
    assert row["radar_library_version"] == "1"
    assert row["algorithm_id"] == "chengdian2_recognition_v1"
    assert row["algorithm_note"] == "kept"
    assert _read_rows(result.raw_output_file)[0]["radar_type"] == "DZKD-舰载1"


def test_normalizes_exact_canonical_or_display_name_and_preserves_binding_after_archive(
    db_session,
    tmp_path: Path,
):
    from app.services.recognition_normalization import (
        bind_published_radar_library,
        normalize_recognition_output,
    )

    version = _published_library(db_session)
    binding = bind_published_radar_library(db_session)
    version.status = "archived"
    db_session.commit()
    source = _write_csv(
        tmp_path / "result.csv",
        [
            {"cluster_id": "A", "radar_type": "DZKD-地基1", "confidence": 0.8},
            {"cluster_id": "B", "radar_type": "舰载一型", "confidence": 0.7},
        ],
    )

    result = normalize_recognition_output(db_session, source, "expert", binding)
    rows = _read_rows(result.output_file)

    assert [row["predicted_radar_id"] for row in rows] == ["1", "4"]
    assert [row["mapping_status"] for row in rows] == ["mapped_by_name", "mapped_by_name"]
    assert [row["emitter_cluster_id"] for row in rows] == ["A", "B"]


def test_normalization_counts_distinct_recognized_models_across_cluster_rows(
    db_session,
    tmp_path: Path,
):
    from app.services.recognition_normalization import (
        bind_published_radar_library,
        normalize_recognition_output,
    )

    _published_library(db_session)
    binding = bind_published_radar_library(db_session)
    source = _write_csv(
        tmp_path / "recognition_result.csv",
        [
            {"emitter_cluster_id": "EC_001", "predicted_radar_id": 1, "radar_type": "DZKD-地基1", "confidence": 0.9},
            {"emitter_cluster_id": "EC_002", "predicted_radar_id": 1, "radar_type": "DZKD-地基1", "confidence": 0.8},
            {"emitter_cluster_id": "EC_003", "predicted_radar_id": 4, "radar_type": "DZKD-舰载1", "confidence": 0.7},
        ],
    )

    result = normalize_recognition_output(db_session, source, "chengdian2_recognition_v1", binding)

    assert result.mapped_count == 3
    assert result.recognized_model_count == 2


def test_marks_unknown_disabled_and_conflicting_evidence_without_guessing(
    db_session,
    tmp_path: Path,
):
    from app.services.recognition_normalization import (
        bind_published_radar_library,
        normalize_recognition_output,
    )

    _published_library(db_session)
    binding = bind_published_radar_library(db_session)
    source = _write_csv(
        tmp_path / "result.csv",
        [
            {"emitter_cluster_id": "A", "predicted_radar_id": "", "radar_type": "Radar_999", "confidence": 0.2, "is_unknown": ""},
            {"emitter_cluster_id": "B", "predicted_radar_id": 10, "radar_type": "DZKD-机载1", "confidence": 0.9},
            {"emitter_cluster_id": "C", "predicted_radar_id": 4, "radar_type": "DZKD-地基1", "confidence": 0.9},
            {"emitter_cluster_id": "D", "predicted_radar_id": 99, "radar_type": "", "confidence": 0.9},
            {"emitter_cluster_id": "E", "predicted_radar_id": "", "radar_type": "DZKD-舰载1", "is_unknown": "true", "confidence": 0.1},
        ],
    )

    rows = _read_rows(
        normalize_recognition_output(db_session, source, "model", binding).output_file
    )

    assert [row["mapping_status"] for row in rows] == [
        "unknown_label",
        "disabled_model",
        "invalid_mapping",
        "invalid_mapping",
        "unknown_label",
    ]
    assert [row["is_unknown"] for row in rows] == ["true", "true", "true", "true", "true"]
    assert rows[0]["predicted_radar_id"] == ""
    assert rows[1]["predicted_radar_id"] == "10"
    assert rows[2]["predicted_radar_id"] == ""
    assert rows[3]["predicted_radar_id"] == ""
    assert rows[4]["predicted_radar_id"] == ""


@pytest.mark.parametrize("confidence", ["not-a-number", -0.1, 1.1])
def test_rejects_invalid_confidence_without_overwriting_source(
    db_session,
    tmp_path: Path,
    confidence: object,
):
    from app.services.recognition_normalization import (
        RecognitionNormalizationError,
        bind_published_radar_library,
        normalize_recognition_output,
    )

    _published_library(db_session)
    binding = bind_published_radar_library(db_session)
    source = _write_csv(
        tmp_path / "result.csv",
        [{"emitter_cluster_id": "A", "radar_type": "DZKD-地基1", "confidence": confidence}],
    )
    original = source.read_bytes()

    with pytest.raises(RecognitionNormalizationError, match="confidence"):
        normalize_recognition_output(db_session, source, "model", binding)

    assert source.read_bytes() == original
    assert not (tmp_path / "raw_recognition_result.csv").exists()


def test_rejects_ambiguous_display_name(db_session, tmp_path: Path):
    from app.services.recognition_normalization import (
        bind_published_radar_library,
        normalize_recognition_output,
    )

    _published_library(db_session)
    duplicate = db_session.query(RadarModelEntry).filter_by(radar_id=4).one()
    duplicate.display_name = "地基一型"
    db_session.commit()
    binding = bind_published_radar_library(db_session)
    source = _write_csv(
        tmp_path / "result.csv",
        [{"emitter_cluster_id": "A", "radar_type": "地基一型", "confidence": 0.5}],
    )

    row = _read_rows(
        normalize_recognition_output(db_session, source, "model", binding).output_file
    )[0]

    assert row["mapping_status"] == "invalid_mapping"
    assert row["predicted_radar_id"] == ""
