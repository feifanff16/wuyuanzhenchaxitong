from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from app.models.algorithm import AlgorithmRunRecord
from app.models.result import RecognitionResult
from app.models.task import Task


def test_recognition_result_api_exposes_persisted_library_mapping_without_reguessing(
    user_a_client,
    db_session,
    tmp_path: Path,
):
    task = Task(
        task_id="TASK_RESULTS_MAPPING",
        task_name="识别映射结果",
        status="completed",
        created_by="U_USER_A",
    )
    conflicting_csv = tmp_path / "recognition_result.csv"
    conflicting_csv.write_text(
        "emitter_cluster_id,radar_type,confidence\n"
        "EC_004,错误文件型号,0.1\n",
        encoding="utf-8",
    )
    run = AlgorithmRunRecord(
        run_id="RUN_RESULTS_MAPPING",
        task_id=task.task_id,
        algorithm_id="chengdian2_recognition_v1",
        algorithm_type="recognition",
        output_file_path=str(conflicting_csv),
        status="success",
        end_time=datetime.now(timezone.utc),
    )
    result = RecognitionResult(
        result_id="RR_RESULTS_MAPPING",
        task_id=task.task_id,
        run_id=run.run_id,
        emitter_cluster_id="EC_004",
        radar_type="舰载一型",
        confidence=0.96,
        is_confirmed=False,
    )
    # These assignments intentionally make the test fail before the ORM/schema
    # migration exists while keeping the fixture constructible.
    result.predicted_radar_id = 4
    result.canonical_name = "DZKD-舰载1"
    result.display_name = "舰载一型"
    result.platform_type = "舰载"
    result.is_unknown = False
    result.raw_class_index = 3
    result.raw_algorithm_label = "DZKD-舰载1"
    result.radar_library_version = 1
    result.mapping_status = "mapped_by_id"
    result.algorithm_id = "chengdian2_recognition_v1"
    db_session.add_all([task, run, result])
    db_session.commit()

    response = user_a_client.get(
        f"/api/tasks/{task.task_id}/recognition-results",
        params={"page": 1, "page_size": 20},
    )

    assert response.status_code == 200, response.text
    row = response.json()["data"][0]
    assert row["predicted_radar_id"] == 4
    assert row["canonical_name"] == "DZKD-舰载1"
    assert row["display_name"] == "舰载一型"
    assert row["platform_type"] == "舰载"
    assert row["radar_library_version"] == 1
    assert row["mapping_status"] == "mapped_by_id"
    assert row["raw_class_index"] == 3
    assert row["raw_algorithm_label"] == "DZKD-舰载1"
    assert row["algorithm_id"] == "chengdian2_recognition_v1"
    assert row["radar_type"] != "错误文件型号"
