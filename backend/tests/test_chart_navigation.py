from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.models.task import Task
from app.services.chart_navigation import select_chart_rows
from app.utils.storage import ensure_task_dirs


def _make_frame(size: int, *, repeated_toa: bool = False) -> pd.DataFrame:
    source_row = np.arange(size, dtype=np.int64)
    toa = source_row // 3 if repeated_toa else source_row
    return pd.DataFrame(
        {
            "pulse_index": source_row[::-1],
            "toa_s": toa.astype(float) / 1_000_000.0,
            "rf_MHz": 1_000.0 + source_row,
            "pw_us": 2.0,
            "pa_dBm": -30.0,
            "doa_deg": 45.0,
        }
    )


def _select_batch(frame: pd.DataFrame, batch_index: int):
    return select_chart_rows(
        frame,
        view_mode="batch",
        batch_index=batch_index,
        batch_size=50_000,
        toa_min_ms=None,
        toa_max_ms=None,
        anchor_toa_ms=None,
        limit=50_000,
    )


def test_batches_are_exact_stable_and_exhaustive():
    frame = _make_frame(100_001, repeated_toa=True)

    selections = [_select_batch(frame, index) for index in range(3)]

    assert [len(item.frame) for item in selections] == [50_000, 50_000, 1]
    combined = pd.concat([item.frame for item in selections])["pulse_index"].tolist()
    expected = (
        frame.assign(_source_row=np.arange(len(frame), dtype=np.int64))
        .sort_values(
            ["toa_s", "pulse_index", "_source_row"],
            kind="mergesort",
        )["pulse_index"]
        .tolist()
    )
    assert combined == expected
    assert len(set(combined)) == len(frame)
    assert selections[0].meta["has_previous"] is False
    assert selections[0].meta["has_next"] is True
    assert selections[2].meta["has_previous"] is True
    assert selections[2].meta["has_next"] is False
    assert selections[2].meta["start_offset"] == 100_000
    assert selections[2].meta["end_offset"] == 100_000


def test_small_window_returns_every_original_candidate():
    frame = _make_frame(10_000)

    selection = select_chart_rows(
        frame,
        view_mode="window",
        batch_index=0,
        batch_size=50_000,
        toa_min_ms=1.0,
        toa_max_ms=2.0,
        anchor_toa_ms=None,
        limit=50_000,
    )

    assert selection.frame["pulse_index"].tolist() == list(range(8_999, 7_998, -1))
    assert selection.meta["matched_points"] == 1_001
    assert selection.meta["truncated"] is False
    assert selection.meta["view_mode"] == "window"


def test_dense_window_returns_contiguous_limit_nearest_anchor():
    frame = _make_frame(60_000)

    selection = select_chart_rows(
        frame,
        view_mode="window",
        batch_index=0,
        batch_size=50_000,
        toa_min_ms=0.0,
        toa_max_ms=60.0,
        anchor_toa_ms=55.0,
        limit=50_000,
    )

    assert len(selection.frame) == 50_000
    assert selection.frame["toa_s"].iloc[0] == pytest.approx(0.01)
    assert selection.frame["toa_s"].iloc[-1] == pytest.approx(0.059999)
    assert selection.meta["candidate_points"] == 60_000
    assert selection.meta["truncated"] is True


@pytest.mark.parametrize(
    "overrides",
    [
        {"view_mode": "window", "toa_min_ms": 5.0, "toa_max_ms": 4.0},
        {"view_mode": "batch", "batch_index": -1},
        {"view_mode": "batch", "batch_size": 49_999},
        {"view_mode": "batch", "batch_size": 50_001},
        {"view_mode": "unknown"},
    ],
)
def test_invalid_navigation_parameters_are_rejected(overrides):
    params = {
        "view_mode": "batch",
        "batch_index": 0,
        "batch_size": 50_000,
        "toa_min_ms": None,
        "toa_max_ms": None,
        "anchor_toa_ms": None,
        "limit": 50_000,
    }
    params.update(overrides)

    with pytest.raises(ValueError):
        select_chart_rows(_make_frame(10), **params)


@pytest.fixture
def chart_task(db_session):
    task_id = "TASK_CHART_NAVIGATION"
    db_session.add(
        Task(
            task_id=task_id,
            task_name="chart navigation",
            status="data_imported",
            created_by="U_USER_A",
        )
    )
    db_session.commit()
    standard_path = Path(ensure_task_dirs(task_id)["standard"]) / "standard_pdw.csv"
    frame = pd.DataFrame(
        {
            "pulse_index": [5, 4, 3, 2, 1, 0],
            "toa_s": [0.000, 0.001, 0.002, 0.003, 0.004, 0.005],
            "rf_MHz": [1000, 1100, 1200, 1300, 1400, 1500],
            "pw_us": [1, 2, 3, 4, 5, 6],
            "pa_dBm": [-10, -20, -30, -40, -50, -60],
            "doa_deg": [10, 20, 30, 40, 50, 60],
        }
    )
    frame.to_csv(standard_path, index=False, encoding="utf-8-sig")
    return task_id


@pytest.fixture
def empty_chart_task(db_session):
    task_id = "TASK_EMPTY_CHART_NAVIGATION"
    db_session.add(
        Task(
            task_id=task_id,
            task_name="empty chart navigation",
            status="created",
            created_by="U_USER_A",
        )
    )
    db_session.commit()
    return task_id


def test_chart_endpoint_returns_requested_batch_for_all_series(user_a_client, chart_task):
    response = user_a_client.get(
        f"/api/tasks/{chart_task}/data/charts",
        params={"view_mode": "batch", "batch_index": 0, "batch_size": 50_000},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["meta"]["batch_index"] == 0
    assert payload["meta"]["batch_size"] == 50_000
    assert payload["meta"]["total_batches"] == 1
    assert payload["meta"]["start_offset"] == 0
    assert payload["meta"]["end_offset"] == 5
    assert payload["meta"]["matched_points"] == 6
    for key in ["rf_toa", "pw_toa", "pa_toa", "doa_toa", "rf_pw", "rf_doa"]:
        assert len(payload[key]) == 6
    assert payload["rf_toa"] == [
        [0.0, 1.0], [1.0, 1.1], [2.0, 1.2],
        [3.0, 1.3], [4.0, 1.4], [5.0, 1.5],
    ]


def test_chart_endpoint_supports_continuous_time_window(user_a_client, chart_task):
    response = user_a_client.get(
        f"/api/tasks/{chart_task}/data/charts",
        params={
            "view_mode": "window",
            "toa_min": 1.0,
            "toa_max": 2.0,
            "anchor_toa": 1.5,
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["meta"]["view_mode"] == "window"
    assert payload["meta"]["matched_points"] == 2
    assert payload["rf_toa"] == [[1.0, 1.1], [2.0, 1.2]]


@pytest.mark.parametrize(
    "params",
    [
        {"view_mode": "batch", "batch_index": 5, "batch_size": 50_000},
        {"view_mode": "batch", "batch_index": 0, "batch_size": 49_999},
        {"view_mode": "batch", "batch_index": 0, "batch_size": 50_001},
        {"view_mode": "window", "toa_min": 3, "toa_max": 2},
    ],
)
def test_chart_endpoint_rejects_invalid_navigation(user_a_client, chart_task, params):
    response = user_a_client.get(f"/api/tasks/{chart_task}/data/charts", params=params)

    assert response.status_code == 400


def test_empty_chart_endpoint_still_validates_navigation(user_a_client, empty_chart_task):
    invalid = user_a_client.get(
        f"/api/tasks/{empty_chart_task}/data/charts",
        params={"view_mode": "batch", "batch_size": 49_999},
    )
    assert invalid.status_code == 400

    valid = user_a_client.get(
        f"/api/tasks/{empty_chart_task}/data/charts",
        params={"view_mode": "batch", "batch_size": 50_000},
    )
    assert valid.status_code == 200
    assert valid.json()["meta"]["total_in_dataset"] == 0
