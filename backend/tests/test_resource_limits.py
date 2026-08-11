from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker

from app.api import analysis, data
from app.core.config import settings
from app.models.data_file import DataFile
from app.models.task import Task
from app.utils.digests import md5_bytes
from app.utils.storage import ensure_task_dirs


TASK_ID = "TASK_RESOURCE_LIMITS"


@pytest.fixture
def resource_task(db_session):
    task = Task(
        task_id=TASK_ID,
        task_name="资源限制测试",
        status="data_imported",
        created_by="U_USER_A",
    )
    db_session.add(task)
    db_session.commit()
    dirs = ensure_task_dirs(TASK_ID)
    input_path = Path(dirs["standard"]) / "standard_pdw.csv"
    input_path.write_text(
        "pulse_index,toa_s,rf_MHz,pw_us,pa_dBm,doa_deg\n"
        "1,0.001,1000,2.5,-30,45\n",
        encoding="utf-8",
    )
    return task


def _init_upload(client, file_size: int, file_md5: str | None = None) -> dict:
    payload = {"file_name": "input.csv", "file_size": file_size}
    if file_md5 is not None:
        payload["file_md5"] = file_md5
    response = client.post(f"/api/tasks/{TASK_ID}/upload/init", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_analysis_run_returns_503_when_algorithm_slots_are_full(
    user_a_client,
    resource_task,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(analysis, "try_acquire_algorithm_slot", lambda: False, raising=False)
    monkeypatch.setattr(analysis, "_execute_analysis_pipeline", lambda *_args, **_kwargs: None)

    response = user_a_client.post(f"/api/tasks/{TASK_ID}/analysis/run", json={})

    assert response.status_code == 503
    assert resource_task.status == "data_imported"


def test_only_one_stale_session_can_claim_the_same_task_for_analysis(
    db_session,
    resource_task,
):
    testing_session = sessionmaker(
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
        bind=db_session.get_bind(),
    )
    first = testing_session()
    second = testing_session()
    try:
        assert first.get(Task, TASK_ID).status == "data_imported"
        assert second.get(Task, TASK_ID).status == "data_imported"

        assert analysis._claim_task_for_analysis(first, TASK_ID, "{}") is True
        first.commit()
        assert analysis._claim_task_for_analysis(second, TASK_ID, "{}") is False
    finally:
        first.close()
        second.close()


def test_non_final_chunk_cannot_exceed_configured_chunk_size(
    user_a_client,
    resource_task,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, "CHUNK_SIZE_BYTES", 4)
    upload = _init_upload(user_a_client, file_size=8)

    response = user_a_client.post(
        f"/api/tasks/{TASK_ID}/upload/{upload['upload_id']}/chunk",
        params={"index": 0},
        files={"file": ("chunk.bin", b"12345", "application/octet-stream")},
    )

    assert response.status_code == 413


def test_final_chunk_cannot_exceed_remaining_declared_bytes(
    user_a_client,
    resource_task,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, "CHUNK_SIZE_BYTES", 4)
    upload = _init_upload(user_a_client, file_size=6)

    response = user_a_client.post(
        f"/api/tasks/{TASK_ID}/upload/{upload['upload_id']}/chunk",
        params={"index": 1},
        files={"file": ("chunk.bin", b"123", "application/octet-stream")},
    )

    assert response.status_code == 413


def test_chunk_progress_ignores_other_in_flight_part_files(
    user_a_client,
    resource_task,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, "CHUNK_SIZE_BYTES", 4)
    upload = _init_upload(user_a_client, file_size=8)
    upload_dir = data._upload_dir(TASK_ID, upload["upload_id"])
    (upload_dir / "chunk_000001.part").write_bytes(b"in-flight")

    response = user_a_client.post(
        f"/api/tasks/{TASK_ID}/upload/{upload['upload_id']}/chunk",
        params={"index": 0},
        files={"file": ("chunk.bin", b"1234", "application/octet-stream")},
    )

    assert response.status_code == 200, response.text
    assert response.json()["uploaded_chunks"] == [0]


def test_complete_upload_rejects_md5_mismatch(
    user_a_client,
    resource_task,
    monkeypatch: pytest.MonkeyPatch,
):
    content = (
        b"pulse_index,toa_s,rf_MHz,pw_us,pa_dBm,doa_deg\n"
        b"1,0.001,1000,2.5,-30,45\n"
    )
    monkeypatch.setattr(settings, "CHUNK_SIZE_BYTES", len(content) + 1)
    wrong_md5 = md5_bytes(b"different content")
    upload = _init_upload(user_a_client, file_size=len(content), file_md5=wrong_md5)
    chunk_response = user_a_client.post(
        f"/api/tasks/{TASK_ID}/upload/{upload['upload_id']}/chunk",
        params={"index": 0},
        files={"file": ("chunk.bin", content, "application/octet-stream")},
    )
    assert chunk_response.status_code == 200, chunk_response.text

    response = user_a_client.post(
        f"/api/tasks/{TASK_ID}/upload/{upload['upload_id']}/complete"
    )

    assert response.status_code == 400
    assert "MD5" in response.json()["detail"]


def test_failed_upload_completion_preserves_previous_dataset(
    user_a_client,
    resource_task,
    db_session,
    storage_root: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    content = (
        b"pulse_index,toa_s,rf_MHz,pw_us,pa_dBm,doa_deg\n"
        b"2,0.002,2000,3.5,-20,55\n"
    )
    monkeypatch.setattr(settings, "CHUNK_SIZE_BYTES", len(content) + 1)
    task_dir = storage_root / "tasks" / TASK_ID
    raw_path = task_dir / "raw" / "input.csv"
    standard_path = task_dir / "standard" / "standard_pdw.csv"
    stats_path = task_dir / "standard" / "stats_meta.json"
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_bytes(b"old raw dataset")
    standard_path.write_text("old standard dataset\n", encoding="utf-8")
    stats_path.write_text('{"old": true}', encoding="utf-8")
    db_session.add(
        DataFile(
            task_id=TASK_ID,
            file_name="input.csv",
            file_path=str(raw_path),
            import_status="imported",
        )
    )
    db_session.commit()

    upload = _init_upload(user_a_client, file_size=len(content))
    response = user_a_client.post(
        f"/api/tasks/{TASK_ID}/upload/{upload['upload_id']}/chunk",
        params={"index": 0},
        files={"file": ("chunk.bin", content, "application/octet-stream")},
    )
    assert response.status_code == 200
    monkeypatch.setattr(
        data,
        "_compute_stats_meta",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("stats failed")),
    )

    with pytest.raises(RuntimeError, match="stats failed"):
        user_a_client.post(f"/api/tasks/{TASK_ID}/upload/{upload['upload_id']}/complete")

    assert raw_path.read_bytes() == b"old raw dataset"
    assert standard_path.read_text(encoding="utf-8") == "old standard dataset\n"
    assert stats_path.read_text(encoding="utf-8") == '{"old": true}'
