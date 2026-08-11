from __future__ import annotations

import csv
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.api.lab import _validate_lab_input_file


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, object]]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_sorted_input_requires_cluster_id_column(tmp_path: Path):
    csv_path = _write_csv(
        tmp_path / "input.csv",
        ["toa_s", "rf_MHz", "pw_us", "doa_deg", "pa_dBm"],
        [{"toa_s": 0.1, "rf_MHz": 1000, "pw_us": 2, "doa_deg": 10, "pa_dBm": -20}],
    )

    with pytest.raises(HTTPException, match="簇ID列"):
        _validate_lab_input_file({"input_format": "sorting_result_csv"}, csv_path)


def test_sorted_input_requires_non_noise_cluster_ids(tmp_path: Path):
    csv_path = _write_csv(
        tmp_path / "input.csv",
        ["emitter_cluster_id", "toa_s", "rf_MHz", "pw_us", "doa_deg", "pa_dBm"],
        [
            {"emitter_cluster_id": "EC_000", "toa_s": 0.1, "rf_MHz": 1000, "pw_us": 2, "doa_deg": 10, "pa_dBm": -20},
            {"emitter_cluster_id": "noise", "toa_s": 0.2, "rf_MHz": 1001, "pw_us": 3, "doa_deg": 11, "pa_dBm": -21},
        ],
    )

    with pytest.raises(HTTPException, match="有效簇ID"):
        _validate_lab_input_file({"input_format": "sorting_result_csv"}, csv_path)


def test_sorted_input_accepts_real_cluster_ids(tmp_path: Path):
    csv_path = _write_csv(
        tmp_path / "input.csv",
        ["emitter_cluster_id", "toa_s", "rf_MHz", "pw_us", "doa_deg", "pa_dBm"],
        [
            {"emitter_cluster_id": "EC_001", "toa_s": 0.1, "rf_MHz": 1000, "pw_us": 2, "doa_deg": 10, "pa_dBm": -20},
            {"emitter_cluster_id": "EC_000", "toa_s": 0.2, "rf_MHz": 1001, "pw_us": 3, "doa_deg": 11, "pa_dBm": -21},
        ],
    )

    _validate_lab_input_file({"input_format": "sorting_result_csv"}, csv_path)
