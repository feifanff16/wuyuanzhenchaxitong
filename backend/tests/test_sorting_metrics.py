from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.api import lab
from app.services.sorting_metrics import (
    compute_unified_recognition_metrics,
    compute_unified_sorting_metrics,
    enrich_sorting_output_truth,
    merge_unified_metrics,
)
from app.api.lab import _build_run_response
from app.api.analysis import _compute_and_merge_sorting_metrics


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return path


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        return list(reader.fieldnames or []), list(reader)


def test_enrich_sorting_truth_by_zero_based_pulse_index(tmp_path: Path):
    input_csv = _write_csv(
        tmp_path / "input.csv",
        ["emitter_id", "dakd ID", "rf_MHz"],
        [
            {"emitter_id": 4, "dakd ID": "DZKD-舰载1", "rf_MHz": 100},
            {"emitter_id": 5, "dakd ID": "DZKD-舰载2", "rf_MHz": 200},
            {"emitter_id": 6, "dakd ID": "DZKD-舰载3", "rf_MHz": 300},
        ],
    )
    output_csv = _write_csv(
        tmp_path / "sorting.csv",
        ["pulse_index", "emitter_cluster_id"],
        [
            {"pulse_index": 2, "emitter_cluster_id": "C2"},
            {"pulse_index": 0, "emitter_cluster_id": "C1"},
        ],
    )

    result = enrich_sorting_output_truth(input_csv, output_csv)

    fields, rows = _read_csv(output_csv)
    assert result == {"has_truth": True, "truth_source": "input_csv_pulse_index_zero_based", "truth_rows": 2}
    assert fields == ["pulse_index", "emitter_cluster_id", "RadarID", "dakd ID"]
    assert [(row["RadarID"], row["dakd ID"]) for row in rows] == [
        ("6", "DZKD-舰载3"),
        ("4", "DZKD-舰载1"),
    ]


def test_enrich_sorting_truth_by_one_based_pulse_index(tmp_path: Path):
    input_csv = _write_csv(
        tmp_path / "input.csv",
        ["RadarID"],
        [{"RadarID": 4}, {"RadarID": 5}],
    )
    output_csv = _write_csv(
        tmp_path / "sorting.csv",
        ["pulse_index", "emitter_cluster_id"],
        [
            {"pulse_index": 1, "emitter_cluster_id": "C1"},
            {"pulse_index": 2, "emitter_cluster_id": "C2"},
        ],
    )

    result = enrich_sorting_output_truth(input_csv, output_csv)

    _, rows = _read_csv(output_csv)
    assert result["truth_source"] == "input_csv_pulse_index_one_based"
    assert [row["RadarID"] for row in rows] == ["4", "5"]


def test_enrich_sorting_truth_preserves_existing_output_truth(tmp_path: Path):
    input_csv = _write_csv(tmp_path / "input.csv", ["RadarID"], [{"RadarID": 4}])
    output_csv = _write_csv(
        tmp_path / "sorting.csv",
        ["pulse_index", "emitter_cluster_id", "RadarID"],
        [{"pulse_index": 0, "emitter_cluster_id": "C1", "RadarID": 99}],
    )
    before = output_csv.read_bytes()

    result = enrich_sorting_output_truth(input_csv, output_csv)

    assert result == {"has_truth": True, "truth_source": "output_csv", "truth_rows": 1}
    assert output_csv.read_bytes() == before


def test_enrich_sorting_truth_refuses_unprovable_alignment(tmp_path: Path):
    input_csv = _write_csv(
        tmp_path / "input.csv",
        ["RadarID"],
        [{"RadarID": 4}, {"RadarID": 5}, {"RadarID": 6}, {"RadarID": 7}],
    )
    output_csv = _write_csv(
        tmp_path / "sorting.csv",
        ["pulse_index", "emitter_cluster_id"],
        [
            {"pulse_index": 1, "emitter_cluster_id": "C1"},
            {"pulse_index": 2, "emitter_cluster_id": "C2"},
        ],
    )
    before = output_csv.read_bytes()

    result = enrich_sorting_output_truth(input_csv, output_csv)

    assert result == {"has_truth": False, "truth_source": "ambiguous_pulse_index", "truth_rows": 0}
    assert output_csv.read_bytes() == before


def test_enrich_sorting_truth_uses_row_order_only_without_pulse_index(tmp_path: Path):
    input_csv = _write_csv(
        tmp_path / "input.csv",
        ["RadarID"],
        [{"RadarID": 4}, {"RadarID": 5}],
    )
    output_csv = _write_csv(
        tmp_path / "sorting.csv",
        ["emitter_cluster_id"],
        [{"emitter_cluster_id": "C1"}, {"emitter_cluster_id": "C2"}],
    )

    result = enrich_sorting_output_truth(input_csv, output_csv)

    _, rows = _read_csv(output_csv)
    assert result["truth_source"] == "input_csv_row_order"
    assert [row["RadarID"] for row in rows] == ["4", "5"]


def test_enrich_sorting_truth_leaves_unlabeled_input_unchanged(tmp_path: Path):
    input_csv = _write_csv(tmp_path / "input.csv", ["rf_MHz"], [{"rf_MHz": 100}])
    output_csv = _write_csv(
        tmp_path / "sorting.csv",
        ["pulse_index", "emitter_cluster_id"],
        [{"pulse_index": 0, "emitter_cluster_id": "C1"}],
    )
    before = output_csv.read_bytes()

    result = enrich_sorting_output_truth(input_csv, output_csv)

    assert result == {"has_truth": False, "truth_source": "none", "truth_rows": 0}
    assert output_csv.read_bytes() == before


def test_lab_sorting_enriches_truth_before_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    input_csv = _write_csv(
        tmp_path / "input.csv",
        ["emitter_id", "dakd ID"],
        [{"emitter_id": 4, "dakd ID": "DZKD-舰载1"}],
    )
    output_csv = _write_csv(
        run_dir / "sorting.csv",
        ["pulse_index", "emitter_cluster_id"],
        [{"pulse_index": 0, "emitter_cluster_id": "C1"}],
    )
    archived_rows: list[dict[str, str]] = []

    monkeypatch.setattr(
        lab,
        "_run_python_plugin",
        lambda *_args, **_kwargs: {"output_file": str(output_csv)},
    )

    def capture_archive(_run_dir, _algorithm_id, run_result):
        _, rows = _read_csv(Path(run_result["output_file"]))
        archived_rows.extend(rows)
        return None

    monkeypatch.setattr(lab, "_archive_sorting_result", capture_archive)

    response = lab._execute_lab_run_body(
        run_id="LAB_TEST",
        run_dir=run_dir,
        plugin_dir=tmp_path,
        manifest={
            "algorithm_id": "test_sorting",
            "algorithm_type": "sorting",
            "runtime": "python",
        },
        input_path=input_csv,
        params={},
        started_at=datetime.now(timezone.utc),
    )

    assert response["status"] == "success"
    assert archived_rows[0]["RadarID"] == "4"
    assert archived_rows[0]["dakd ID"] == "DZKD-舰载1"
    assert response["outputs"]["truth_enrichment"]["has_truth"] is True


def test_enriched_sorting_output_produces_numeric_recognition_accuracy(tmp_path: Path):
    input_csv = _write_csv(
        tmp_path / "input.csv",
        ["emitter_id", "dakd ID"],
        [
            {"emitter_id": 4, "dakd ID": "DZKD-舰载1"},
            {"emitter_id": 4, "dakd ID": "DZKD-舰载1"},
            {"emitter_id": 5, "dakd ID": "DZKD-舰载2"},
        ],
    )
    sorting_csv = _write_csv(
        tmp_path / "sorting.csv",
        ["pulse_index", "emitter_cluster_id"],
        [
            {"pulse_index": 0, "emitter_cluster_id": "C1"},
            {"pulse_index": 1, "emitter_cluster_id": "C1"},
            {"pulse_index": 2, "emitter_cluster_id": "C2"},
        ],
    )
    recognition_csv = _write_csv(
        tmp_path / "recognition.csv",
        ["emitter_cluster_id", "predicted_radar_id", "radar_type"],
        [
            {"emitter_cluster_id": "C1", "predicted_radar_id": 4, "radar_type": "DZKD-舰载1"},
            {"emitter_cluster_id": "C2", "predicted_radar_id": 4, "radar_type": "DZKD-舰载1"},
        ],
    )

    enrich_sorting_output_truth(input_csv, sorting_csv)
    metrics = compute_unified_recognition_metrics(sorting_csv, recognition_csv)

    assert metrics["has_truth"] is True
    assert isinstance(metrics["recognition_accuracy"], float)
    assert metrics["recognition_accuracy"] == pytest.approx(2 / 3)


def test_recognition_metrics_prefer_verified_radar_id(tmp_path: Path):
    sorting_csv = _write_csv(
        tmp_path / "sorting.csv",
        ["emitter_cluster_id", "RadarID", "dakd ID"],
        [
            {"emitter_cluster_id": "EC_001", "RadarID": 4, "dakd ID": "DZKD-舰载1"},
            {"emitter_cluster_id": "EC_001", "RadarID": 4, "dakd ID": "DZKD-舰载1"},
        ],
    )
    recognition_csv = _write_csv(
        tmp_path / "recognition.csv",
        ["emitter_cluster_id", "predicted_radar_id", "radar_type"],
        [{"emitter_cluster_id": "EC_001", "predicted_radar_id": 4, "radar_type": "错误旧名称"}],
    )

    metrics = compute_unified_recognition_metrics(sorting_csv, recognition_csv)

    assert metrics["recognition_accuracy"] == 1.0
    assert metrics["per_cluster_result"]["EC_001"]["predicted_radar_id"] == "4"


def test_recognition_metrics_count_pulses_not_majority_only(tmp_path: Path):
    sorting_csv = _write_csv(
        tmp_path / "sorting.csv",
        ["emitter_cluster_id", "RadarID", "dakd ID"],
        [
            {"emitter_cluster_id": "EC_001", "RadarID": 1, "dakd ID": "A"},
            {"emitter_cluster_id": "EC_001", "RadarID": 1, "dakd ID": "A"},
            {"emitter_cluster_id": "EC_001", "RadarID": 2, "dakd ID": "B"},
        ],
    )
    recognition_csv = _write_csv(
        tmp_path / "recognition.csv",
        ["emitter_cluster_id", "predicted_radar_id", "radar_type"],
        [{"emitter_cluster_id": "EC_001", "predicted_radar_id": 1, "radar_type": "A"}],
    )

    metrics = compute_unified_recognition_metrics(sorting_csv, recognition_csv)

    assert metrics["has_truth"] is True
    assert metrics["truth_source"] == "sorting_csv_pulse_truth"
    assert metrics["correct_pulses"] == 2
    assert metrics["total_pulses"] == 3
    assert metrics["recognition_accuracy"] == pytest.approx(2 / 3)


def test_lab_recognition_count_uses_distinct_models_for_cluster_rows(tmp_path: Path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    sorting_csv = _write_csv(
        tmp_path / "sorting.csv",
        ["emitter_cluster_id", "RadarID"],
        [
            {"emitter_cluster_id": "EC_001", "RadarID": 1},
            {"emitter_cluster_id": "EC_002", "RadarID": 1},
            {"emitter_cluster_id": "EC_003", "RadarID": 4},
        ],
    )
    recognition_csv = _write_csv(
        run_dir / "recognition_result.csv",
        ["emitter_cluster_id", "predicted_radar_id", "radar_type", "mapping_status", "confidence"],
        [
            {"emitter_cluster_id": "EC_001", "predicted_radar_id": 1, "radar_type": "DZKD-地基1", "mapping_status": "mapped_by_id", "confidence": 0.91},
            {"emitter_cluster_id": "EC_002", "predicted_radar_id": 1, "radar_type": "DZKD-地基1", "mapping_status": "mapped_by_id", "confidence": 0.92},
            {"emitter_cluster_id": "EC_003", "predicted_radar_id": 4, "radar_type": "DZKD-舰载1", "mapping_status": "mapped_by_id", "confidence": 0.93},
        ],
    )

    response = _build_run_response(
        run_dir,
        {
            "algorithm_type": "recognition",
            "input_file": str(sorting_csv),
            "outputs": {"output_file": str(recognition_csv)},
        },
    )

    assert response["metrics"]["emitters_recognized"] == 2
    assert response["metrics"]["detected_source_count"] == 2


def test_accuracy_uses_cluster_majority_and_original_pulse_count(tmp_path: Path):
    input_csv = _write_csv(
        tmp_path / "input.csv",
        ["RadarID"],
        [{"RadarID": value} for value in [1, 1, 2, 2, 2, 3]],
    )
    output_csv = _write_csv(
        tmp_path / "output.csv",
        ["pulse_index", "emitter_cluster_id"],
        [
            {"pulse_index": 0, "emitter_cluster_id": "C1"},
            {"pulse_index": 1, "emitter_cluster_id": "C1"},
            {"pulse_index": 2, "emitter_cluster_id": "C1"},
            {"pulse_index": 3, "emitter_cluster_id": "C2"},
            {"pulse_index": 4, "emitter_cluster_id": "C2"},
        ],
    )

    metrics = compute_unified_sorting_metrics(input_csv, output_csv)

    assert metrics["has_truth"] is True
    assert metrics["truth_source"] == "input_csv_aligned"
    assert metrics["correct_pulses"] == 4
    assert metrics["total_pulses"] == 6
    assert metrics["accuracy"] == pytest.approx(4 / 6)
    assert metrics["sorting_rate"] == pytest.approx(4 / 6)
    assert metrics["majority_vote_accuracy"] == pytest.approx(4 / 6)


def test_lab_response_does_not_replace_original_denominator_with_output_count(tmp_path: Path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    input_csv = _write_csv(
        tmp_path / "input.csv",
        ["RadarID"],
        [{"RadarID": value} for value in [1, 1, 2, 2, 2, 3]],
    )
    output_csv = _write_csv(
        run_dir / "result.csv",
        ["pulse_index", "emitter_cluster_id"],
        [
            {"pulse_index": 0, "emitter_cluster_id": "C1"},
            {"pulse_index": 1, "emitter_cluster_id": "C1"},
            {"pulse_index": 2, "emitter_cluster_id": "C1"},
            {"pulse_index": 3, "emitter_cluster_id": "C2"},
            {"pulse_index": 4, "emitter_cluster_id": "C2"},
        ],
    )

    response = _build_run_response(
        run_dir,
        {
            "algorithm_type": "sorting",
            "input_file": str(input_csv),
            "outputs": {"output_file": str(output_csv)},
        },
    )

    assert response["metrics"]["correct_pulses"] == 4
    assert response["metrics"]["total_pulses"] == 6
    assert response["metrics"]["accuracy"] == pytest.approx(4 / 6)


def test_truth_missing_returns_explicit_missing_state(tmp_path: Path):
    input_csv = _write_csv(tmp_path / "input.csv", ["rf_MHz"], [{"rf_MHz": 100}, {"rf_MHz": 200}])
    output_csv = _write_csv(
        tmp_path / "output.csv",
        ["pulse_index", "emitter_cluster_id"],
        [{"pulse_index": 0, "emitter_cluster_id": "C1"}],
    )

    metrics = compute_unified_sorting_metrics(input_csv, output_csv)

    assert metrics["has_truth"] is False
    assert metrics["truth_source"] == "none"
    assert metrics["accuracy"] is None
    assert metrics["sorting_rate"] is None
    assert metrics["majority_vote_accuracy"] is None
    assert metrics["correct_pulses"] is None
    assert metrics["total_pulses"] == 2


def test_empty_output_with_available_truth_has_zero_accuracy(tmp_path: Path):
    input_csv = _write_csv(tmp_path / "input.csv", ["RadarID"], [{"RadarID": 1}, {"RadarID": 2}])
    output_csv = _write_csv(tmp_path / "output.csv", ["pulse_index", "emitter_cluster_id"], [])

    metrics = compute_unified_sorting_metrics(input_csv, output_csv)

    assert metrics["has_truth"] is True
    assert metrics["truth_source"] == "input_csv_aligned"
    assert metrics["correct_pulses"] == 0
    assert metrics["total_pulses"] == 2
    assert metrics["accuracy"] == 0.0


def test_noise_clusters_remain_in_denominator_but_cannot_score(tmp_path: Path):
    input_csv = _write_csv(
        tmp_path / "input.csv",
        ["RadarID"],
        [{"RadarID": value} for value in [1, 1, 2]],
    )
    output_csv = _write_csv(
        tmp_path / "output.csv",
        ["pulse_index", "emitter_cluster_id"],
        [
            {"pulse_index": 0, "emitter_cluster_id": "C1"},
            {"pulse_index": 1, "emitter_cluster_id": "EC_000"},
            {"pulse_index": 2, "emitter_cluster_id": "C2"},
        ],
    )

    metrics = compute_unified_sorting_metrics(input_csv, output_csv)

    assert metrics["correct_pulses"] == 2
    assert metrics["accuracy"] == pytest.approx(2 / 3)
    assert metrics["utilization"] == pytest.approx(2 / 3)
    assert metrics["pulse_utilization"] == pytest.approx(2 / 3)
    assert metrics["pred_cluster_count"] == 2
    assert "EC_000" not in metrics["per_cluster_majority"]


def test_invalid_and_out_of_range_indexes_never_score_or_count_as_utilized(tmp_path: Path):
    input_csv = _write_csv(tmp_path / "input.csv", ["RadarID"], [{"RadarID": 1}, {"RadarID": 2}])
    output_csv = _write_csv(
        tmp_path / "output.csv",
        ["pulse_index", "emitter_cluster_id", "RadarID"],
        [
            {"pulse_index": "bad", "emitter_cluster_id": "C1", "RadarID": 1},
            {"pulse_index": -1, "emitter_cluster_id": "C2", "RadarID": 2},
            {"pulse_index": 2, "emitter_cluster_id": "C3", "RadarID": 2},
        ],
    )

    metrics = compute_unified_sorting_metrics(input_csv, output_csv)

    assert metrics["correct_pulses"] == 0
    assert metrics["total_pulses"] == 2
    assert metrics["accuracy"] == 0.0
    assert metrics["utilization"] == 0.0
    assert metrics["pulse_utilization"] == 0.0
    assert metrics["pred_cluster_count"] == 0
    assert 0.0 <= metrics["accuracy"] <= 1.0


def test_duplicate_pulse_indexes_are_counted_once(tmp_path: Path):
    input_csv = _write_csv(tmp_path / "input.csv", ["RadarID"], [{"RadarID": 1}, {"RadarID": 2}])
    output_csv = _write_csv(
        tmp_path / "output.csv",
        ["pulse_index", "emitter_cluster_id"],
        [
            {"pulse_index": 0, "emitter_cluster_id": "C1"},
            {"pulse_index": 0, "emitter_cluster_id": "C2"},
            {"pulse_index": 1, "emitter_cluster_id": "C2"},
        ],
    )

    metrics = compute_unified_sorting_metrics(input_csv, output_csv)

    assert metrics["correct_pulses"] == 2
    assert metrics["accuracy"] == 1.0
    assert metrics["utilization"] == 1.0


def test_majority_vote_tie_uses_smallest_truth_id(tmp_path: Path):
    input_csv = _write_csv(tmp_path / "input.csv", ["RadarID"], [{"RadarID": 2}, {"RadarID": 1}])
    output_csv = _write_csv(
        tmp_path / "output.csv",
        ["pulse_index", "emitter_cluster_id"],
        [
            {"pulse_index": 0, "emitter_cluster_id": "C1"},
            {"pulse_index": 1, "emitter_cluster_id": "C1"},
        ],
    )

    metrics = compute_unified_sorting_metrics(input_csv, output_csv)

    assert metrics["per_cluster_majority"]["C1"]["truth_id"] == 1
    assert metrics["correct_pulses"] == 1


def test_majority_vote_tie_supports_text_truth_ids(tmp_path: Path):
    input_csv = _write_csv(tmp_path / "input.csv", ["RadarID"], [{"RadarID": "B"}, {"RadarID": "A"}])
    output_csv = _write_csv(
        tmp_path / "output.csv",
        ["pulse_index", "emitter_cluster_id"],
        [
            {"pulse_index": 0, "emitter_cluster_id": "C1"},
            {"pulse_index": 1, "emitter_cluster_id": "C1"},
        ],
    )

    metrics = compute_unified_sorting_metrics(input_csv, output_csv)

    assert metrics["has_truth"] is True
    assert metrics["per_cluster_majority"]["C1"]["truth_id"] == "A"


def test_unified_metrics_override_and_preserve_algorithm_diagnostics():
    algorithm_metrics = {
        "accuracy": 0.99,
        "sorting_rate": 0.98,
        "majority_vote_accuracy": 0.97,
        "correct_pulses": 97,
        "total_pulses": 100,
        "utilization": 1.2,
        "pulse_utilization": 1.2,
        "has_truth": False,
        "truth_source": "algorithm",
        "pred_cluster_count": 99,
        "per_cluster_majority": {"algorithm": {}},
    }
    unified = {
        "has_truth": True,
        "truth_source": "input_csv_aligned",
        "accuracy": 0.5,
        "sorting_rate": 0.5,
        "majority_vote_accuracy": 0.5,
        "correct_pulses": 5,
        "total_pulses": 10,
        "true_cluster_count": 2,
        "pred_cluster_count": 2,
        "per_cluster_majority": {},
        "utilization": 0.5,
        "pulse_utilization": 0.5,
    }

    merged = merge_unified_metrics(algorithm_metrics, unified)

    for key in ("accuracy", "sorting_rate", "majority_vote_accuracy"):
        assert merged[key] == 0.5
    assert merged["correct_pulses"] == 5
    assert merged["total_pulses"] == 10
    assert merged["algorithm_reported_accuracy"] == 0.99
    assert merged["algorithm_reported_sorting_rate"] == 0.98
    assert merged["algorithm_reported_majority_vote_accuracy"] == 0.97
    assert merged["algorithm_reported_correct_pulses"] == 97
    assert merged["algorithm_reported_total_pulses"] == 100
    assert merged["utilization"] == 0.5
    assert merged["pulse_utilization"] == 0.5
    assert merged["has_truth"] is True
    assert merged["truth_source"] == "input_csv_aligned"
    assert merged["pred_cluster_count"] == 2
    assert merged["per_cluster_majority"] == {}
    assert merged["algorithm_reported_utilization"] == 1.2
    assert merged["algorithm_reported_pulse_utilization"] == 1.2
    assert merged["algorithm_reported_has_truth"] is False
    assert merged["algorithm_reported_truth_source"] == "algorithm"
    assert merged["algorithm_reported_pred_cluster_count"] == 99
    assert merged["algorithm_reported_per_cluster_majority"] == {"algorithm": {}}


def test_missing_truth_clears_algorithm_reported_accuracy_from_unified_fields():
    merged = merge_unified_metrics(
        {"accuracy": 0.99, "sorting_rate": 0.98},
        {
            "has_truth": False,
            "truth_source": "none",
            "accuracy": None,
            "sorting_rate": None,
            "majority_vote_accuracy": None,
            "correct_pulses": None,
            "total_pulses": 10,
            "pred_cluster_count": 2,
            "per_cluster_majority": {},
            "utilization": 0.8,
        },
    )

    assert merged["accuracy"] is None
    assert merged["sorting_rate"] is None
    assert merged["majority_vote_accuracy"] is None
    assert merged["algorithm_reported_accuracy"] == 0.99
    assert merged["algorithm_reported_sorting_rate"] == 0.98


def test_lab_compute_error_returns_canonical_missing_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    input_csv = _write_csv(tmp_path / "input.csv", ["RadarID"], [{"RadarID": 1}])
    output_csv = _write_csv(
        run_dir / "result.csv",
        ["pulse_index", "emitter_cluster_id"],
        [{"pulse_index": 0, "emitter_cluster_id": "C1"}],
    )
    (run_dir / "metrics.json").write_text(
        '{"accuracy": 0.99, "sorting_rate": 0.99, "utilization": 1.2}',
        encoding="utf-8",
    )

    def fail_compute(*_args, **_kwargs):
        raise RuntimeError("forced metric failure")

    monkeypatch.setattr("app.services.sorting_metrics.compute_unified_sorting_metrics", fail_compute)

    response = _build_run_response(
        run_dir,
        {
            "algorithm_type": "sorting",
            "input_file": str(input_csv),
            "outputs": {"output_file": str(output_csv)},
        },
    )

    metrics = response["metrics"]
    assert metrics["has_truth"] is False
    assert metrics["truth_source"] == "none"
    assert metrics["accuracy"] is None
    assert metrics["sorting_rate"] is None
    assert metrics["majority_vote_accuracy"] is None
    assert metrics["correct_pulses"] == 0
    assert metrics["utilization"] == 0.0
    assert metrics["pulse_utilization"] == 0.0
    assert metrics["algorithm_reported_accuracy"] == 0.99
    assert metrics["algorithm_reported_sorting_rate"] == 0.99
    assert metrics["algorithm_reported_utilization"] == 1.2


@pytest.mark.parametrize("input_case", ["none", "missing_path"])
def test_lab_missing_input_returns_canonical_missing_state(tmp_path: Path, input_case: str):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    output_csv = _write_csv(
        run_dir / "result.csv",
        ["pulse_index", "emitter_cluster_id"],
        [{"pulse_index": 0, "emitter_cluster_id": "C1"}],
    )
    (run_dir / "metrics.json").write_text(
        '{"accuracy": 0.99, "sorting_rate": 0.99, "purity": 0.96, "utilization": 1.2}',
        encoding="utf-8",
    )
    input_file = None if input_case == "none" else str(tmp_path / "does-not-exist.csv")

    response = _build_run_response(
        run_dir,
        {
            "algorithm_type": "sorting",
            "input_file": input_file,
            "outputs": {"output_file": str(output_csv)},
        },
    )

    metrics = response["metrics"]
    assert metrics["has_truth"] is False
    assert metrics["truth_source"] == "none"
    assert metrics["accuracy"] is None
    assert metrics["sorting_rate"] is None
    assert metrics["majority_vote_accuracy"] is None
    assert metrics["correct_pulses"] == 0
    assert metrics["utilization"] == 0.0
    assert metrics["pulse_utilization"] == 0.0
    assert metrics["algorithm_reported_accuracy"] == 0.99
    assert metrics["algorithm_reported_sorting_rate"] == 0.99
    assert metrics["algorithm_reported_utilization"] == 1.2
    assert metrics["purity"] == 0.96


def test_analysis_compute_error_returns_canonical_missing_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    output_dir = tmp_path / "sorting"
    output_dir.mkdir()
    input_csv = _write_csv(tmp_path / "input.csv", ["RadarID"], [{"RadarID": 1}])
    output_csv = _write_csv(
        output_dir / "result.csv",
        ["pulse_index", "emitter_cluster_id"],
        [{"pulse_index": 0, "emitter_cluster_id": "C1"}],
    )
    (output_dir / "metrics.json").write_text(
        '{"accuracy": 0.99, "sorting_rate": 0.99, "utilization": 1.2}',
        encoding="utf-8",
    )

    def fail_compute(*_args, **_kwargs):
        raise RuntimeError("forced metric failure")

    monkeypatch.setattr("app.services.sorting_metrics.compute_unified_sorting_metrics", fail_compute)

    metrics = _compute_and_merge_sorting_metrics(input_csv, output_csv, output_dir, "test_sorter")

    assert metrics["has_truth"] is False
    assert metrics["truth_source"] == "none"
    assert metrics["accuracy"] is None
    assert metrics["sorting_rate"] is None
    assert metrics["majority_vote_accuracy"] is None
    assert metrics["correct_pulses"] == 0
    assert metrics["utilization"] == 0.0
    assert metrics["pulse_utilization"] == 0.0
    assert metrics["algorithm_reported_accuracy"] == 0.99
    assert metrics["algorithm_reported_sorting_rate"] == 0.99
    assert metrics["algorithm_reported_utilization"] == 1.2
