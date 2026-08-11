from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.api import analysis
from app.models.emitter import EmitterActivity, EmitterInfo
from app.models.radar_library import RadarLibraryVersion, RadarModelEntry
from app.models.result import RecognitionResult, SortingResult
from app.models.task import Task
from app.services.radar_library import export_version_files
from app.utils.digests import sha256_file
from app.utils.algorithm_registry import AlgorithmPlugin


TASK_ID = "TASK_TRANSACTION_TEST"
OLD_SORT_RUN = "RUN_OLD_SORT"
OLD_RECOGNITION_RUN = "RUN_OLD_RECOGNITION"


def _plugin(algorithm_type: str) -> AlgorithmPlugin:
    algorithm_id = f"test_{algorithm_type}"
    manifest = {
        "algorithm_id": algorithm_id,
        "algorithm_name": algorithm_id,
        "algorithm_type": algorithm_type,
        "version": "test",
        "entry": "main.py",
        "runtime": "python",
    }
    return AlgorithmPlugin(
        algorithm_id=algorithm_id,
        algorithm_name=algorithm_id,
        algorithm_type=algorithm_type,
        version="test",
        path=Path("."),
        entry="main.py",
        params={},
        runtime="python",
        manifest=manifest,
    )


@pytest.fixture
def transaction_scenario(
    db_session,
    tmp_path: Path,
    storage_root: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    old_time = datetime.now(timezone.utc) - timedelta(days=1)
    task = Task(
        task_id=TASK_ID,
        task_name="重分析事务测试",
        description="原任务说明",
        task_time=old_time,
        status="completed",
        created_by="U_USER_A",
    )
    old_emitter = EmitterInfo(
        emitter_id="EM_OLD",
        emitter_name="旧目标",
        appear_count=1,
        is_confirmed_target=False,
    )
    db_session.add_all(
        [
            task,
            SortingResult(
                result_id="SR_OLD",
                task_id=TASK_ID,
                run_id=OLD_SORT_RUN,
                pulse_index=1,
                toa_s=0.001,
                emitter_cluster_id="EC_OLD",
            ),
            RecognitionResult(
                result_id="RR_OLD",
                task_id=TASK_ID,
                run_id=OLD_RECOGNITION_RUN,
                emitter_cluster_id="EC_OLD",
                emitter_type="旧类型",
            ),
            old_emitter,
            EmitterActivity(
                activity_id="ACT_OLD",
                emitter_id="EM_OLD",
                task_id=TASK_ID,
            ),
        ]
    )
    library = RadarLibraryVersion(
        version_id="RLV_TRANSACTION_V1",
        version_no=1,
        status="published",
        source_row_count=1,
        model_count=1,
    )
    db_session.add(library)
    db_session.add(
        RadarModelEntry(
            version_id=library.version_id,
            radar_id=1,
            canonical_name="新雷达",
            display_name="新雷达",
            platform_type="其他",
            sample_count=1,
            features={},
            is_enabled=True,
        )
    )
    db_session.commit()
    export_version_files(db_session, library)

    standard_dir = storage_root / "tasks" / TASK_ID / "standard"
    standard_dir.mkdir(parents=True)
    input_file = standard_dir / "standard_pdw.csv"
    input_file.write_text(
        "pulse_index,toa_s,rf_MHz,pw_us,pa_dBm,doa_deg,RadarID,dakd ID\n"
        "1,0.001,1000,2.5,-30,45,1,新雷达\n",
        encoding="utf-8",
    )
    sorting_output = tmp_path / "sorting.csv"
    sorting_output.write_text(
        "pulse_index,toa_s,rf_MHz,pw_us,pa_dBm,doa_deg,emitter_cluster_id,confidence\n"
        "1,0.001,1000,2.5,-30,45,EC_NEW,0.9\n",
        encoding="utf-8",
    )
    recognition_output = tmp_path / "recognition.csv"
    recognition_output.write_text(
        "emitter_cluster_id,emitter_type,radar_type,work_mode,frequency_range_MHz,"
        "pw_range_us,pri_feature,doa_range_deg,confidence\n"
        "EC_NEW,新类型,新雷达,搜索,900-1100,2-3,fixed,40-50,0.95\n",
        encoding="utf-8",
    )

    plugins = {"sorting": _plugin("sorting"), "recognition": _plugin("recognition")}

    class FakeRegistry:
        def __init__(self, _path):
            pass

        def resolve(self, algorithm_type: str, _requested_id=None):
            return plugins[algorithm_type]

    dirs = {
        "sorting": str(tmp_path / "sorting"),
        "recognition": str(tmp_path / "recognition"),
        "logs": str(tmp_path / "logs"),
    }
    for path in dirs.values():
        Path(path).mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(analysis, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(analysis, "AlgorithmRegistry", FakeRegistry)
    monkeypatch.setattr(analysis, "ensure_task_dirs", lambda _task_id: dirs)
    monkeypatch.setattr(analysis, "_clear_cancel", lambda _task_id: None)
    monkeypatch.setattr(analysis, "release_algorithm_slot", lambda: None)
    monkeypatch.setattr(analysis, "_write_log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(analysis, "_emit_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        analysis,
        "_compute_and_merge_sorting_metrics",
        lambda *_args, **_kwargs: {"has_truth": False, "pred_cluster_count": 1, "utilization": 1.0},
    )
    return input_file, sorting_output, recognition_output


def test_failed_reanalysis_keeps_previous_results(
    db_session,
    transaction_scenario,
    monkeypatch: pytest.MonkeyPatch,
):
    _input_file, sorting_output, _recognition_output = transaction_scenario

    def run_plugin(plugin, _config, _task_id):
        if plugin.algorithm_type == "sorting":
            return {"output_file": str(sorting_output)}
        raise RuntimeError("recognition failed")

    monkeypatch.setattr(analysis, "_run_plugin", run_plugin)

    analysis._execute_analysis_pipeline(TASK_ID)

    task = db_session.query(Task).filter(Task.task_id == TASK_ID).one()
    sorting_runs = {row.run_id for row in db_session.query(SortingResult).filter_by(task_id=TASK_ID)}
    recognition_runs = {row.run_id for row in db_session.query(RecognitionResult).filter_by(task_id=TASK_ID)}
    activities = db_session.query(EmitterActivity).filter_by(task_id=TASK_ID).all()
    assert task.status == "failed"
    assert sorting_runs == {OLD_SORT_RUN}
    assert recognition_runs == {OLD_RECOGNITION_RUN}
    assert [activity.activity_id for activity in activities] == ["ACT_OLD"]


def test_successful_reanalysis_atomically_replaces_previous_results(
    db_session,
    transaction_scenario,
    monkeypatch: pytest.MonkeyPatch,
):
    input_file, sorting_output, recognition_output = transaction_scenario
    before_hash = sha256_file(input_file)
    task_before = db_session.query(Task).filter(Task.task_id == TASK_ID).one()
    old_time = task_before.task_time
    assert analysis._claim_task_for_analysis(
        db_session,
        TASK_ID,
        '{"percent": 5}',
    ) is True
    db_session.commit()

    plugin_configs: dict[str, dict] = {}

    def run_plugin(plugin, config, _task_id):
        plugin_configs[plugin.algorithm_type] = config
        output = sorting_output if plugin.algorithm_type == "sorting" else recognition_output
        return {"output_file": str(output), "emitters_recognized": 1}

    monkeypatch.setattr(analysis, "_run_plugin", run_plugin)

    analysis._execute_analysis_pipeline(TASK_ID)

    task = db_session.query(Task).filter(Task.task_id == TASK_ID).one()
    sorting = db_session.query(SortingResult).filter_by(task_id=TASK_ID).all()
    recognition = db_session.query(RecognitionResult).filter_by(task_id=TASK_ID).all()
    activities = db_session.query(EmitterActivity).filter_by(task_id=TASK_ID).all()
    assert task.status == "completed"
    assert task.task_time.replace(tzinfo=timezone.utc) > old_time.replace(tzinfo=timezone.utc)
    assert analysis._active_analysis_input_file(TASK_ID) == input_file
    assert plugin_configs["sorting"]["input_file"] == str(input_file)
    with Path(plugin_configs["recognition"]["input_file"]).open(
        "r", encoding="utf-8-sig", newline=""
    ) as handle:
        recognition_input_row = next(csv.DictReader(handle))
    assert recognition_input_row["RadarID"] == "1"
    assert recognition_input_row["dakd ID"] == "新雷达"
    assert sha256_file(input_file) == before_hash
    assert len(sorting) == 1 and sorting[0].run_id != OLD_SORT_RUN
    assert len(recognition) == 1 and recognition[0].run_id != OLD_RECOGNITION_RUN
    assert recognition[0].emitter_cluster_id == "EC_NEW"
    assert recognition[0].predicted_radar_id == 1
    assert recognition[0].canonical_name == "新雷达"
    assert recognition[0].display_name == "新雷达"
    assert recognition[0].radar_library_version == 1
    assert recognition[0].mapping_status == "mapped_by_name"
    assert recognition[0].algorithm_id == "test_recognition"
    assert len(activities) == 1
    assert activities[0].emitter_id == recognition[0].matched_target_id
