from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.core.config import settings
from app.models.radar_library import RadarLibraryVersion, RadarModelEntry
from app.services.radar_library import export_version_files
from app.services.recognition_normalization import (
    apply_radar_library_binding,
    bind_published_radar_library,
)
from app.utils import storage


@pytest.fixture(autouse=True)
def stub_lab_execution(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api import lab

    def fake_execute(**kwargs):
        return {
            "run_id": kwargs["run_id"],
            "status": "success",
            "outputs": {},
        }

    monkeypatch.setattr(lab, "_execute_lab_run", fake_execute)


def test_normal_user_cannot_create_lab_run(user_a_client, csv_upload) -> None:
    response = user_a_client.post(
        "/api/lab/runs",
        files=csv_upload,
        data={"algorithm_id": "pdw_cleaning_v1", "params": "{}"},
    )

    assert response.status_code == 403


@pytest.mark.parametrize(
    "filename",
    ["../escape.csv", r"..\..\backend\app\main.py", r"C:\temp\overwrite.csv"],
)
def test_safe_upload_name_rejects_escaping_filename(filename: str) -> None:
    safe_upload_name = getattr(storage, "safe_upload_name", None)

    assert callable(safe_upload_name), "safe_upload_name 尚未实现"
    with pytest.raises(ValueError, match="非法路径"):
        safe_upload_name(filename, {".csv", ".xlsx", ".xls"})


def test_lab_upload_rejects_escaping_data_filename(admin_client) -> None:
    response = admin_client.post(
        "/api/lab/runs",
        files={
            "file": (
                "../escape.csv",
                b"pulse_index,toa_s,rf_MHz,pw_us,pa_dBm,doa_deg\n",
                "text/csv",
            )
        },
        data={"algorithm_id": "pdw_cleaning_v1", "params": "{}"},
    )

    assert response.status_code == 400


def test_lab_upload_rejects_escaping_model_filename(admin_client, csv_upload) -> None:
    files = {
        **csv_upload,
        "model_file": ("../model.joblib", b"model", "application/octet-stream"),
    }
    response = admin_client.post(
        "/api/lab/runs",
        files=files,
        data={"algorithm_id": "pdw_cleaning_v1", "params": "{}"},
    )

    assert response.status_code == 400


def test_lab_upload_rejects_oversized_file(
    admin_client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "MAX_FILE_SIZE_BYTES", 16)
    response = admin_client.post(
        "/api/lab/runs",
        files={"file": ("input.csv", b"x" * 17, "text/csv")},
        data={"algorithm_id": "pdw_cleaning_v1", "params": "{}"},
    )

    assert response.status_code == 413


def test_lab_run_id_rejects_path_syntax(admin_client) -> None:
    response = admin_client.get("/api/lab/runs/..%5Cescape")

    assert response.status_code == 400


def test_lab_recognition_normalizes_before_success(
    db_session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api import lab

    version = RadarLibraryVersion(
        version_id="RLV_LAB_V1",
        version_no=1,
        status="published",
        source_row_count=1,
        model_count=1,
    )
    db_session.add(version)
    db_session.add(
        RadarModelEntry(
            version_id=version.version_id,
            radar_id=1,
            canonical_name="DZKD-地基1",
            display_name="地基一型",
            platform_type="地基",
            model_no=1,
            sample_count=1,
            features={},
            is_enabled=True,
        )
    )
    db_session.commit()
    export_version_files(db_session, version)
    binding = bind_published_radar_library(db_session)
    params = apply_radar_library_binding(
        {
            "_radar_library_version": 999,
            "_radar_library_version_id": "ATTACKER",
            "_radar_library_labels_csv": "C:/fake.csv",
        },
        binding,
    )
    run_dir = tmp_path / "LAB_RECOGNITION"
    run_dir.mkdir()
    input_path = tmp_path / "sorting.csv"
    input_path.write_text(
        "emitter_cluster_id,RadarID\nEC_001,1\n",
        encoding="utf-8",
    )
    captured: dict[str, object] = {}

    def fake_run(_plugin_dir, _manifest, output_dir, _input_path, received_params):
        captured.update(received_params)
        output = output_dir / "recognition_result.csv"
        output.write_text(
            "emitter_cluster_id,predicted_radar_id,radar_type,confidence\n"
            "EC_001,1,DZKD-地基1,0.95\n",
            encoding="utf-8",
        )
        return {"output_file": str(output), "emitters_recognized": 1}

    monkeypatch.setattr(lab, "_run_python_plugin", fake_run)
    monkeypatch.setattr(lab, "SessionLocal", lambda: db_session, raising=False)

    response = lab._execute_lab_run_body(
        run_id="LAB_RECOGNITION",
        run_dir=run_dir,
        plugin_dir=tmp_path,
        manifest={
            "algorithm_id": "test_recognition",
            "algorithm_type": "recognition",
            "runtime": "python",
        },
        input_path=input_path,
        params=params,
        started_at=datetime.now(timezone.utc),
    )

    assert response["status"] == "success"
    assert response["outputs"]["radar_library_version"] == 1
    assert response["metrics"]["recognition_accuracy"] == pytest.approx(1.0)
    assert response["metrics"]["correct_emitters"] == 1
    assert response["result"]["rows"][0]["predicted_radar_id"] == "1"
    assert response["result"]["rows"][0]["display_name"] == "地基一型"
    assert captured["_radar_library_version_id"] == version.version_id
    assert captured["_radar_library_version"] == 1
    assert Path(str(captured["_radar_library_labels_csv"])).is_file()
