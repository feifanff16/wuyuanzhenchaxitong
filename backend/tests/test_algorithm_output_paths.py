from __future__ import annotations

import ast
import csv
from pathlib import Path

import pytest

from app.api import analysis, lab
from app.models.algorithm import AlgorithmRunRecord
from app.models.radar_library import RadarLibraryVersion, RadarModelEntry
from app.models.task import Task
from app.services.radar_library import export_version_files
from app.utils import storage
from app.utils.algorithm_registry import AlgorithmPlugin
from app.utils.algorithm_registry import AlgorithmRegistry


TASK_ID = "TASK_OUTPUT_PATHS"


def test_deleted_xidian_identify_is_not_present_or_discoverable():
    algorithms_root = Path(__file__).resolve().parents[2] / "algorithms"
    registry = AlgorithmRegistry(algorithms_root)

    assert not (algorithms_root / "xidian_radar_identification").exists()
    assert "xidian_identify" not in registry.plugins
    assert "xidian_identify" not in registry.config.get("params", {})


def _plugin(algorithm_type: str, plugin_dir: Path | None = None) -> AlgorithmPlugin:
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
        path=plugin_dir or Path("."),
        entry="main.py",
        params={},
        runtime="python",
        manifest=manifest,
    )


def _write_sorting_output(path: Path, marker: int) -> None:
    path.write_text(
        "pulse_index,toa_s,rf_MHz,pw_us,pa_dBm,doa_deg,emitter_cluster_id,confidence\n"
        f"{marker},0.001,1000,2.5,-30,45,EC_{marker:03d},0.9\n",
        encoding="utf-8",
    )


def _write_recognition_output(path: Path, marker: int) -> None:
    path.write_text(
        "emitter_cluster_id,emitter_type,radar_type,work_mode,frequency_range_MHz,"
        "pw_range_us,pri_feature,doa_range_deg,confidence\n"
        f"EC_{marker:03d},type_{marker},radar,search,900-1100,2-3,fixed,40-50,0.95\n",
        encoding="utf-8",
    )


def test_formal_runs_are_isolated_and_recognition_uses_same_sorting_output(
    db_session,
    storage_root: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    task = Task(
        task_id=TASK_ID,
        task_name="run output path test",
        status="data_imported",
        created_by="U_USER_A",
    )
    db_session.add(task)
    library = RadarLibraryVersion(
        version_id="RLV_PIPELINE_V1",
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
            canonical_name="radar",
            display_name="Radar One",
            platform_type="other",
            sample_count=1,
            features={},
            is_enabled=True,
        )
    )
    db_session.commit()
    export_version_files(db_session, library)

    task_dir = storage_root / "tasks" / TASK_ID
    input_file = task_dir / "standard" / "standard_pdw.csv"
    input_file.parent.mkdir(parents=True)
    input_file.write_text(
        "pulse_index,toa_s,rf_MHz,pw_us,pa_dBm,doa_deg\n"
        "1,0.001,1000,2.5,-30,45\n",
        encoding="utf-8",
    )

    plugins = {"sorting": _plugin("sorting"), "recognition": _plugin("recognition")}

    class FakeRegistry:
        def __init__(self, _path: Path):
            pass

        def resolve(self, algorithm_type: str, _requested_id=None) -> AlgorithmPlugin:
            return plugins[algorithm_type]

    calls: list[dict[str, str]] = []
    run_number = 0

    def run_plugin(plugin: AlgorithmPlugin, config: dict, _task_id: str) -> dict:
        nonlocal run_number
        output_dir = Path(config["output_dir"])
        calls.append(
            {
                "stage": plugin.algorithm_type,
                "input_file": config["input_file"],
                "output_dir": config["output_dir"],
                "precreated": str(output_dir.is_dir()),
                "radar_library_version": str(config.get("params", {}).get("_radar_library_version", "")),
            }
        )
        output_dir.mkdir(parents=True, exist_ok=True)
        if plugin.algorithm_type == "sorting":
            run_number += 1
            output_file = output_dir / "sorting_result.csv"
            _write_sorting_output(output_file, run_number)
            return {"output_file": str(output_file)}
        output_file = output_dir / "recognition_result.csv"
        _write_recognition_output(output_file, run_number)
        return {"output_file": str(output_file), "emitters_recognized": 1}

    monkeypatch.setattr(analysis, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(analysis, "AlgorithmRegistry", FakeRegistry)
    monkeypatch.setattr(analysis, "_run_plugin", run_plugin)
    monkeypatch.setattr(analysis, "_clear_cancel", lambda _task_id: None)
    monkeypatch.setattr(analysis, "release_algorithm_slot", lambda: None)
    monkeypatch.setattr(analysis, "_write_log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(analysis, "_emit_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        analysis,
        "_compute_and_merge_sorting_metrics",
        lambda *_args, **_kwargs: {
            "has_truth": False,
            "pred_cluster_count": 1,
            "utilization": 1.0,
        },
    )

    analysis._execute_analysis_pipeline(TASK_ID)
    first_sorting = Path(calls[0]["output_dir"])
    first_recognition = Path(calls[1]["output_dir"])
    first_sorting_file = first_sorting / "sorting_result.csv"
    first_sorting_text = first_sorting_file.read_text(encoding="utf-8")

    analysis._execute_analysis_pipeline(TASK_ID)
    second_sorting = Path(calls[2]["output_dir"])
    second_recognition = Path(calls[3]["output_dir"])

    assert first_sorting != second_sorting
    assert first_recognition != second_recognition
    assert first_sorting_file.exists()
    assert first_sorting_file.read_text(encoding="utf-8") == first_sorting_text
    assert all(call["precreated"] == "True" for call in calls)

    expected_prefix = task_dir / "algorithm_output"
    for call, algorithm_id in (
        (calls[0], "test_sorting"),
        (calls[1], "test_recognition"),
        (calls[2], "test_sorting"),
        (calls[3], "test_recognition"),
    ):
        output_dir = Path(call["output_dir"])
        assert output_dir.parent.parent == expected_prefix / call["stage"]
        assert output_dir.parent.name == algorithm_id
        assert output_dir.name.startswith("RUN_")

    assert calls[1]["input_file"] == str(first_sorting / "sorting_result.csv")
    assert calls[3]["input_file"] == str(second_sorting / "sorting_result.csv")
    assert calls[1]["radar_library_version"] == "1"
    assert calls[3]["radar_library_version"] == "1"
    with (second_recognition / "recognition_result.csv").open(
        "r", encoding="utf-8-sig", newline=""
    ) as handle:
        normalized = next(csv.DictReader(handle))
    assert normalized["predicted_radar_id"] == "1"
    assert normalized["radar_library_version"] == "1"
    assert normalized["display_name"] == "Radar One"


def test_storage_builds_the_run_level_algorithm_directory(storage_root: Path):
    builder = getattr(storage, "ensure_algorithm_run_dir", None)
    assert callable(builder), "storage must expose ensure_algorithm_run_dir"
    run_dir = Path(builder(TASK_ID, "sorting", "test_sorting", "RUN_ABC12345"))
    assert run_dir == (
        storage_root
        / "tasks"
        / TASK_ID
        / "algorithm_output"
        / "sorting"
        / "test_sorting"
        / "RUN_ABC12345"
    )
    assert run_dir.is_dir()


@pytest.mark.parametrize(
    "unsafe_id",
    ["", ".", "..", "C:", r"C:\x", r"\\server\share\x", "/absolute", "~", "a/b", r"a\b"],
)
def test_storage_rejects_unsafe_path_ids(unsafe_id: str):
    with pytest.raises(ValueError):
        storage.get_task_dir(unsafe_id)


def test_storage_accepts_normal_id_and_resolves_below_storage_root(storage_root: Path):
    task_dir = Path(storage.get_task_dir("TASK_SAFE_001"))
    assert task_dir == (storage_root / "tasks" / "TASK_SAFE_001").resolve()
    assert task_dir.is_relative_to(storage_root.resolve())


def test_storage_containment_guard_rejects_resolved_escape(storage_root: Path):
    resolver = getattr(storage, "_resolve_storage_path", None)
    assert callable(resolver), "storage must verify resolved containment"
    with pytest.raises(ValueError, match="越界"):
        resolver("..", "outside")


@pytest.mark.parametrize("field", ["task_id", "stage", "algorithm_id", "run_id"])
@pytest.mark.parametrize("unsafe_id", ["", ".", "..", "C:", r"C:\x", r"\\server\share\x"])
def test_algorithm_run_builder_rejects_unsafe_id_in_every_slot(
    field: str,
    unsafe_id: str,
):
    values = {
        "task_id": "TASK_SAFE",
        "stage": "sorting",
        "algorithm_id": "algorithm_safe",
        "run_id": "RUN_SAFE",
    }
    values[field] = unsafe_id
    with pytest.raises(ValueError):
        storage.ensure_algorithm_run_dir(**values)


def _contains_name(node: ast.AST, name: str) -> bool:
    return any(isinstance(child, ast.Name) and child.id == name for child in ast.walk(node))


@pytest.mark.parametrize(
    "adapter_dir",
    [
        "chengdian1_identify",
        "chengdian1_sorting",
        "chengdian2_sorting",
        "xidian_cnn_transformer_identify",
        "zhongshan_identify",
        "zhongshan_sorting",
    ],
)
def test_adapter_treats_platform_output_dir_as_final_directory(adapter_dir: str):
    entry = Path(__file__).resolve().parents[2] / "algorithms" / adapter_dir / "main.py"
    module = ast.parse(entry.read_text(encoding="utf-8"), filename=str(entry))
    nested_result_dirs = []
    for node in ast.walk(module):
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if not any(isinstance(target, ast.Name) and target.id == "result_dir" for target in targets):
            continue
        value = node.value
        if (
            isinstance(value, ast.BinOp)
            and isinstance(value.op, ast.Div)
            and _contains_name(value.left, "output_dir")
        ):
            nested_result_dirs.append(node.lineno)
    assert not nested_result_dirs, (
        f"platform output_dir is already the final result directory: lines {nested_result_dirs}"
    )


def test_formal_and_lab_python_runners_use_run_directory_as_cwd(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    plugin_dir = tmp_path / "plugin_source"
    plugin_dir.mkdir()
    entry = plugin_dir / "main.py"
    entry.write_text(
        "import os\n"
        "from pathlib import Path\n"
        "def run(config):\n"
        "    Path('relative-intermediate.txt').write_text('cwd', encoding='utf-8')\n"
        "    Path('run-id.txt').write_text(str(config['run_id']), encoding='utf-8')\n"
        "    Path('mpl-config-dir.txt').write_text(os.environ.get('MPLCONFIGDIR', ''), encoding='utf-8')\n"
        "    output = Path(config['output_dir']) / 'result.csv'\n"
        "    output.write_text('value\\n1\\n', encoding='utf-8')\n"
        "    return {'output_file': str(output)}\n",
        encoding="utf-8",
    )
    source_files_before = {path.relative_to(plugin_dir) for path in plugin_dir.rglob("*") if path.is_file()}
    monkeypatch.setattr(analysis, "_cancel_requested", lambda _task_id: False)

    formal_dir = tmp_path / "formal" / "RUN_FORMAL"
    formal_dir.mkdir(parents=True)
    formal_result = analysis._run_plugin(
        _plugin("sorting", plugin_dir),
        {
            "task_id": TASK_ID,
            "run_id": "RUN_FORMAL",
            "input_file": str(tmp_path / "input.csv"),
            "output_dir": str(formal_dir),
            "params": {},
            "algorithm": _plugin("sorting", plugin_dir).manifest,
        },
        TASK_ID,
        timeout_seconds=10,
    )
    assert Path(formal_result["output_file"]).parent == formal_dir
    assert (formal_dir / "relative-intermediate.txt").exists()
    assert (formal_dir / "run-id.txt").read_text(encoding="utf-8") == "RUN_FORMAL"
    expected_mpl_cache = (Path(analysis.settings.STORAGE_ROOT) / "cache" / "matplotlib").resolve()
    assert Path((formal_dir / "mpl-config-dir.txt").read_text(encoding="utf-8")) == expected_mpl_cache

    lab_dir = tmp_path / "lab" / "LAB_RUN"
    lab_dir.mkdir(parents=True)
    lab_result = lab._run_python_plugin(
        plugin_dir,
        _plugin("sorting", plugin_dir).manifest,
        lab_dir,
        tmp_path / "input.csv",
        {"timeout_seconds": 10},
    )
    assert Path(lab_result["output_file"]).parent == lab_dir
    assert (lab_dir / "relative-intermediate.txt").exists()
    assert (lab_dir / "run-id.txt").read_text(encoding="utf-8") == "LAB_RUN"
    assert Path((lab_dir / "mpl-config-dir.txt").read_text(encoding="utf-8")) == expected_mpl_cache

    source_files_after = {path.relative_to(plugin_dir) for path in plugin_dir.rglob("*") if path.is_file()}
    assert source_files_after == source_files_before


@pytest.mark.parametrize(
    "relative_path",
    [
        "algorithms/chengdian1_identify/main.py",
        "algorithms/chengdian1_sorting/main.py",
        "algorithms/chengdian2_sorting/main.py",
        "algorithms/zhongshan_sorting/main.py",
        "backend/scripts/bench_algorithms.py",
    ],
)
def test_runtime_sources_do_not_use_drive_root_tmp(relative_path: str):
    project_root = Path(__file__).resolve().parents[2]
    source = (project_root / relative_path).read_text(encoding="utf-8")
    assert '"/tmp/matplotlib"' not in source
    assert "'/tmp/matplotlib'" not in source




@pytest.mark.parametrize(
    (
        "case",
        "failure_stage",
        "cancelled",
        "expected_sorting_status",
        "expected_recognition_status",
    ),
    [
        ("sorting_failed", "sorting", False, "failed", "pending"),
        ("recognition_failed", "recognition", False, "success", "failed"),
        ("sorting_cancelled", "sorting", True, "cancelled", "pending"),
        ("recognition_cancelled", "recognition", True, "success", "cancelled"),
    ],
)
def test_formal_pipeline_run_record_status_matrix(
    case: str,
    failure_stage: str,
    cancelled: bool,
    expected_sorting_status: str,
    expected_recognition_status: str,
    db_session,
    storage_root: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    task_id = f"TASK_{case.upper()}"
    db_session.add(
        Task(
            task_id=task_id,
            task_name=case,
            status="data_imported",
            created_by="U_USER_A",
        )
    )
    library = RadarLibraryVersion(
        version_id=f"RLV_{case.upper()}",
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
            canonical_name="radar",
            display_name="Radar One",
            platform_type="other",
            sample_count=1,
            features={},
            is_enabled=True,
        )
    )
    db_session.commit()
    export_version_files(db_session, library)
    input_file = storage_root / "tasks" / task_id / "standard" / "standard_pdw.csv"
    input_file.parent.mkdir(parents=True)
    input_file.write_text(
        "pulse_index,toa_s,rf_MHz,pw_us,pa_dBm,doa_deg\n"
        "1,0.001,1000,2.5,-30,45\n",
        encoding="utf-8",
    )

    plugins = {"sorting": _plugin("sorting"), "recognition": _plugin("recognition")}

    class FakeRegistry:
        def __init__(self, _path: Path):
            pass

        def resolve(self, algorithm_type: str, _requested_id=None) -> AlgorithmPlugin:
            return plugins[algorithm_type]

    committed_run_ids: dict[str, str] = {}

    def run_plugin(plugin: AlgorithmPlugin, config: dict, _task_id: str) -> dict:
        records = db_session.query(AlgorithmRunRecord).filter_by(task_id=task_id).all()
        assert len(records) == 2
        assert all(record.run_id for record in records)
        committed_run_ids.update({record.algorithm_type: record.run_id for record in records})
        assert config["run_id"] == committed_run_ids[plugin.algorithm_type]
        assert Path(config["output_dir"]).name == config["run_id"]
        if plugin.algorithm_type == failure_stage:
            if cancelled:
                raise analysis.AnalysisCancelled()
            raise RuntimeError(f"{failure_stage} failed")

        output_dir = Path(config["output_dir"])
        if plugin.algorithm_type == "sorting":
            output_file = output_dir / "sorting_result.csv"
            _write_sorting_output(output_file, 1)
            return {"output_file": str(output_file)}
        output_file = output_dir / "recognition_result.csv"
        _write_recognition_output(output_file, 1)
        return {"output_file": str(output_file), "emitters_recognized": 1}

    monkeypatch.setattr(analysis, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(analysis, "AlgorithmRegistry", FakeRegistry)
    monkeypatch.setattr(analysis, "_run_plugin", run_plugin)
    monkeypatch.setattr(analysis, "_clear_cancel", lambda _task_id: None)
    monkeypatch.setattr(analysis, "release_algorithm_slot", lambda: None)
    monkeypatch.setattr(analysis, "_write_log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(analysis, "_emit_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        analysis,
        "_compute_and_merge_sorting_metrics",
        lambda *_args, **_kwargs: {
            "has_truth": False,
            "pred_cluster_count": 1,
            "utilization": 1.0,
        },
    )

    analysis._execute_analysis_pipeline(task_id)

    records = {
        record.algorithm_type: record
        for record in db_session.query(AlgorithmRunRecord).filter_by(task_id=task_id).all()
    }
    assert committed_run_ids == {
        "sorting": records["sorting"].run_id,
        "recognition": records["recognition"].run_id,
    }
    assert records["sorting"].status == expected_sorting_status
    assert records["recognition"].status == expected_recognition_status
    assert db_session.query(Task).filter_by(task_id=task_id).one().status == "failed"
    for stage, algorithm_id in (("sorting", "test_sorting"), ("recognition", "test_recognition")):
        assert (
            storage_root
            / "tasks"
            / task_id
            / "algorithm_output"
            / stage
            / algorithm_id
            / records[stage].run_id
        ).is_dir()
