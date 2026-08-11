from __future__ import annotations

from pathlib import Path

import pytest


def _truth_csv() -> bytes:
    return (
        "RadarID,TOA,DOA,CF,PW,PA,dakd ID\n"
        "1,0.000000,10,100,1.0,-40,DZKD-地基1\n"
        "1,0.001000,12,110,2.0,-42,DZKD-地基1\n"
        "1,0.003000,14,120,3.0,-44,DZKD-地基1\n"
        "2,0.000000,20,200,4.0,-50,DZKD-地基2\n"
        "2,0.002000,22,220,6.0,-52,DZKD-地基2\n"
    ).encode("utf-8")


def _write_truth_csv(path: Path) -> Path:
    path.write_bytes(_truth_csv())
    return path


def test_extracts_model_mapping_units_statistics_and_pri(tmp_path: Path):
    from app.services.radar_library import extract_radar_models

    result = extract_radar_models(_write_truth_csv(tmp_path / "truth.csv"))

    assert result.row_count == 5
    assert [model.radar_id for model in result.models] == [1, 2]
    first = result.models[0]
    assert first.canonical_name == "DZKD-地基1"
    assert first.platform_type == "地基"
    assert first.model_no == 1
    assert first.sample_count == 3
    assert first.features["rf_MHz"]["min"] == 100.0
    assert first.features["rf_MHz"]["median"] == 110.0
    assert first.features["pw_us"]["max"] == 3.0
    assert first.features["pri_us"]["median"] == 1500.0
    assert len(first.features["rf_MHz"]["support"]) == 8


def test_extracts_standardized_aliases_and_converts_toa_us(tmp_path: Path):
    from app.services.radar_library import extract_radar_models

    path = tmp_path / "standard.csv"
    path.write_text(
        "emitter_id,toa_us,doa_deg,rf_MHz,pw_us,pa_dBm,dzkdgl ID\n"
        "4,0,30,9000,1.2,-60,DZKD-舰载1\n"
        "4,100,32,9100,1.4,-62,DZKD-舰载1\n",
        encoding="utf-8",
    )

    model = extract_radar_models(path).models[0]

    assert model.radar_id == 4
    assert model.platform_type == "舰载"
    assert model.features["pri_us"]["median"] == 100.0


@pytest.mark.parametrize(
    "content, expected",
    [
        (
            "RadarID,TOA,DOA,CF,PW,PA,dakd ID\n"
            "1,0,10,100,1,-40,DZKD-地基1\n"
            "1,1,10,100,1,-40,DZKD-地基2\n",
            "同一 RadarID 对应多个型号名称",
        ),
        (
            "RadarID,TOA,DOA,CF,PW,dakd ID\n"
            "1,0,10,100,1,DZKD-地基1\n",
            "缺少必需字段",
        ),
        (
            "RadarID,TOA,DOA,CF,PW,PA,dakd ID\n"
            "1,not-a-number,10,100,1,-40,DZKD-地基1\n",
            "存在非法数值",
        ),
    ],
)
def test_rejects_invalid_truth_data_without_creating_models(tmp_path: Path, content: str, expected: str):
    from app.services.radar_library import RadarLibraryValidationError, extract_radar_models

    path = tmp_path / "invalid.csv"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(RadarLibraryValidationError, match=expected):
        extract_radar_models(path)


def test_admin_import_publish_export_and_read_current(admin_client, storage_root: Path):
    imported = admin_client.post(
        "/api/radar-library/imports",
        files={"file": ("truth.csv", _truth_csv(), "text/csv")},
    )
    assert imported.status_code == 201, imported.text
    draft = imported.json()
    assert draft["status"] == "draft"
    assert draft["model_count"] == 2
    assert Path(draft["source_path"]).is_relative_to(storage_root)

    published = admin_client.post(
        f"/api/radar-library/versions/{draft['version_id']}/publish"
    )
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "published"

    current = admin_client.get("/api/radar-library/current")
    assert current.status_code == 200
    assert current.json()["version_id"] == draft["version_id"]

    models = admin_client.get(
        f"/api/radar-library/versions/{draft['version_id']}/models"
    )
    assert models.status_code == 200
    assert [item["radar_id"] for item in models.json()["data"]] == [1, 2]

    for export_format, expected_header in {
        "labels": "radar_id,canonical_name,display_name,platform_type,model_no,enabled,library_version",
        "summary": "radar_id,model_key,family,family_cn,radar_model_ref,aoa_deg_start,aoa_deg_end,mode_count",
        "modes": "radar_id,model_key,family,family_cn,radar_model_ref,mode_name,mode_name_cn",
    }.items():
        exported = admin_client.get(
            f"/api/radar-library/versions/{draft['version_id']}/export",
            params={"format": export_format},
        )
        assert exported.status_code == 200
        assert exported.text.startswith(expected_header)


def test_only_admin_can_mutate_and_all_authenticated_users_can_read(
    admin_client, user_a_client
):
    forbidden = user_a_client.post(
        "/api/radar-library/imports",
        files={"file": ("truth.csv", _truth_csv(), "text/csv")},
    )
    assert forbidden.status_code == 403

    imported = admin_client.post(
        "/api/radar-library/imports",
        files={"file": ("truth.csv", _truth_csv(), "text/csv")},
    )
    assert imported.status_code == 201
    version_id = imported.json()["version_id"]

    readable = user_a_client.get(f"/api/radar-library/versions/{version_id}/models")
    assert readable.status_code == 200

    update = user_a_client.put(
        f"/api/radar-library/versions/{version_id}/models/1",
        json={"display_name": "越权修改"},
    )
    assert update.status_code == 403


def test_allows_only_one_draft_and_published_versions_are_immutable(admin_client):
    first = admin_client.post(
        "/api/radar-library/imports",
        files={"file": ("truth.csv", _truth_csv(), "text/csv")},
    )
    assert first.status_code == 201
    version_id = first.json()["version_id"]

    duplicate = admin_client.post(
        "/api/radar-library/imports",
        files={"file": ("truth.csv", _truth_csv(), "text/csv")},
    )
    assert duplicate.status_code == 409

    assert admin_client.post(
        f"/api/radar-library/versions/{version_id}/publish"
    ).status_code == 200
    immutable = admin_client.put(
        f"/api/radar-library/versions/{version_id}/models/1",
        json={"display_name": "不应成功"},
    )
    assert immutable.status_code == 409


def test_clones_current_version_edits_disables_and_archives_previous(admin_client):
    first = admin_client.post(
        "/api/radar-library/imports",
        files={"file": ("truth.csv", _truth_csv(), "text/csv")},
    ).json()
    assert admin_client.post(
        f"/api/radar-library/versions/{first['version_id']}/publish"
    ).status_code == 200

    cloned = admin_client.post("/api/radar-library/drafts", json={})
    assert cloned.status_code == 201, cloned.text
    second_id = cloned.json()["version_id"]
    updated = admin_client.put(
        f"/api/radar-library/versions/{second_id}/models/1",
        json={"display_name": "地基一号", "remark": "人工复核"},
    )
    assert updated.status_code == 200
    assert updated.json()["display_name"] == "地基一号"
    disabled = admin_client.post(
        f"/api/radar-library/versions/{second_id}/models/2/disable"
    )
    assert disabled.status_code == 200
    assert disabled.json()["is_enabled"] is False

    assert admin_client.post(
        f"/api/radar-library/versions/{second_id}/publish"
    ).status_code == 200
    versions = admin_client.get("/api/radar-library/versions").json()
    statuses = {item["version_id"]: item["status"] for item in versions}
    assert statuses[first["version_id"]] == "archived"
    assert statuses[second_id] == "published"


def test_rejects_malformed_feature_profiles_when_editing_a_draft(admin_client):
    draft = admin_client.post(
        "/api/radar-library/imports",
        files={"file": ("truth.csv", _truth_csv(), "text/csv")},
    ).json()

    malformed = admin_client.put(
        f"/api/radar-library/versions/{draft['version_id']}/models/1",
        json={
            "features": {
                "rf_MHz": {
                    "unit": "MHz",
                    "min": 120,
                    "p05": 110,
                    "median": 100,
                    "p95": 90,
                    "max": 80,
                    "support": [1, 2],
                }
            }
        },
    )

    assert malformed.status_code == 422


def test_filters_models_by_numeric_radar_id(admin_client):
    draft = admin_client.post(
        "/api/radar-library/imports",
        files={"file": ("truth.csv", _truth_csv(), "text/csv")},
    ).json()
    version_id = draft["version_id"]
    renamed = admin_client.put(
        f"/api/radar-library/versions/{version_id}/models/1",
        json={"canonical_name": "正式甲", "display_name": "友好甲"},
    )
    assert renamed.status_code == 200

    filtered = admin_client.get(
        f"/api/radar-library/versions/{version_id}/models",
        params={"keyword": "1"},
    )

    assert filtered.status_code == 200
    assert [item["radar_id"] for item in filtered.json()["data"]] == [1]


def test_export_failure_does_not_publish_draft(admin_client, db_session, monkeypatch):
    from app.models.radar_library import RadarLibraryVersion
    from app.services import radar_library as service

    draft = admin_client.post(
        "/api/radar-library/imports",
        files={"file": ("truth.csv", _truth_csv(), "text/csv")},
    ).json()
    monkeypatch.setattr(
        service,
        "export_version_files",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk full")),
    )

    with pytest.raises(OSError, match="disk full"):
        service.publish_version(db_session, draft["version_id"], "U_ADMIN")

    db_session.expire_all()
    version = db_session.get(RadarLibraryVersion, draft["version_id"])
    assert version.status == "draft"
    assert version.published_at is None


def test_can_discard_only_a_draft(admin_client):
    draft = admin_client.post(
        "/api/radar-library/imports",
        files={"file": ("truth.csv", _truth_csv(), "text/csv")},
    ).json()

    discarded = admin_client.delete(
        f"/api/radar-library/versions/{draft['version_id']}"
    )

    assert discarded.status_code == 200
    assert admin_client.get(
        f"/api/radar-library/versions/{draft['version_id']}/models"
    ).status_code == 404


def test_seed_initial_library_is_idempotent(db_session, tmp_path: Path):
    from app.models.radar_library import RadarLibraryVersion, RadarModelEntry
    from app.services.radar_library import ensure_initial_radar_library

    source = _write_truth_csv(tmp_path / "seed.csv")

    first = ensure_initial_radar_library(db_session, source)
    second = ensure_initial_radar_library(db_session, source)

    assert first.version_id == second.version_id
    assert first.version_no == 1
    assert first.status == "published"
    assert db_session.query(RadarLibraryVersion).count() == 1
    assert db_session.query(RadarModelEntry).count() == 2


def test_seed_snapshot_recreates_real_v1_and_is_idempotent(db_session):
    from app.models.radar_library import RadarLibraryVersion, RadarModelEntry
    from app.services.radar_library import (
        EXPECTED_INITIAL_MAPPING,
        ensure_initial_radar_library_from_snapshot,
    )

    snapshot_path = Path(__file__).resolve().parents[1] / "app" / "data" / "radar_library_v1_seed.json"

    first = ensure_initial_radar_library_from_snapshot(db_session, snapshot_path)
    second = ensure_initial_radar_library_from_snapshot(db_session, snapshot_path)

    assert first.version_id == second.version_id
    assert first.version_no == 1
    assert first.status == "published"
    assert first.source_filename == "PDW_receiver_1.csv"
    assert first.source_sha256 == "aab81e9de4276dc5017f377d740cdcd53a8b305b8fdb502803e38d5c4b06a5eb"
    assert first.source_row_count == 500962
    assert first.model_count == 19
    models = db_session.query(RadarModelEntry).order_by(RadarModelEntry.radar_id).all()
    assert [model.radar_id for model in models] == list(range(1, 20))
    assert {model.radar_id: model.canonical_name for model in models} == EXPECTED_INITIAL_MAPPING
    assert db_session.query(RadarLibraryVersion).count() == 1
