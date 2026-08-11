"""Stable PDW selection for chart batch and time-window navigation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

CHART_BATCH_SIZE = 50_000


@dataclass(frozen=True)
class ChartSelection:
    frame: pd.DataFrame
    meta: dict[str, Any]


def load_ordered_pdw(csv_path: Path) -> pd.DataFrame:
    return _stable_order(pd.read_csv(csv_path))


def _stable_order(frame: pd.DataFrame) -> pd.DataFrame:
    ordered = frame.copy()
    ordered["_source_row"] = np.arange(len(ordered), dtype=np.int64)
    if "toa_s" not in ordered.columns and "toa_us" in ordered.columns:
        ordered["toa_s"] = pd.to_numeric(
            ordered["toa_us"], errors="coerce"
        ) / 1_000_000.0
    if "toa_s" not in ordered.columns:
        raise ValueError("PDW data is missing toa_s/toa_us")
    ordered["toa_s"] = pd.to_numeric(ordered["toa_s"], errors="coerce")
    if "pulse_index" in ordered.columns:
        pulse_order = pd.to_numeric(ordered["pulse_index"], errors="coerce")
        ordered["_pulse_order"] = pulse_order.fillna(ordered["_source_row"])
    else:
        ordered["_pulse_order"] = ordered["_source_row"]
    return ordered.sort_values(
        ["toa_s", "_pulse_order", "_source_row"],
        kind="mergesort",
    ).reset_index(drop=True)


def _base_meta(ordered: pd.DataFrame) -> dict[str, Any]:
    total = len(ordered)
    return {
        "total_in_dataset": total,
        "toa_global_min": float(ordered["toa_s"].min() * 1000.0) if total else None,
        "toa_global_max": float(ordered["toa_s"].max() * 1000.0) if total else None,
    }


def select_chart_rows(
    frame: pd.DataFrame,
    *,
    view_mode: str,
    batch_index: int,
    batch_size: int,
    toa_min_ms: float | None,
    toa_max_ms: float | None,
    anchor_toa_ms: float | None,
    limit: int,
) -> ChartSelection:
    ordered = _stable_order(frame)
    if view_mode not in {"batch", "window"}:
        raise ValueError("view_mode must be batch or window")
    if batch_size != CHART_BATCH_SIZE:
        raise ValueError(f"batch_size must be exactly {CHART_BATCH_SIZE}")
    if batch_size > limit:
        raise ValueError(f"batch_size exceeds chart point limit {limit}")
    if view_mode == "window":
        if (
            toa_min_ms is None
            or toa_max_ms is None
            or not np.isfinite(toa_min_ms)
            or not np.isfinite(toa_max_ms)
            or toa_min_ms > toa_max_ms
        ):
            raise ValueError("window mode requires a valid toa_min <= toa_max")
        anchor = (
            (toa_min_ms + toa_max_ms) / 2.0
            if anchor_toa_ms is None
            else anchor_toa_ms
        )
        if not np.isfinite(anchor):
            raise ValueError("anchor_toa must be finite")
        toa_ms = ordered["toa_s"] * 1000.0
        candidates = ordered[(toa_ms >= toa_min_ms) & (toa_ms <= toa_max_ms)]
        candidate_count = len(candidates)
        truncated = candidate_count > limit
        if truncated:
            candidate_toa_ms = candidates["toa_s"].to_numpy(dtype=float) * 1000.0
            insertion = int(np.searchsorted(candidate_toa_ms, anchor, side="left"))
            start = max(0, min(insertion - limit // 2, candidate_count - limit))
            selected = candidates.iloc[start : start + limit].copy()
        else:
            selected = candidates.copy()
        meta = {
            **_base_meta(ordered),
            "view_mode": "window",
            "batch_index": None,
            "batch_size": batch_size,
            "total_batches": (len(ordered) + batch_size - 1) // batch_size if len(ordered) else 0,
            "start_offset": int(selected.index[0]) if len(selected) else None,
            "end_offset": int(selected.index[-1]) if len(selected) else None,
            "has_previous": False,
            "has_next": False,
            "candidate_points": candidate_count,
            "matched_points": len(selected),
            "toa_min": float(selected["toa_s"].min() * 1000.0) if len(selected) else toa_min_ms,
            "toa_max": float(selected["toa_s"].max() * 1000.0) if len(selected) else toa_max_ms,
            "requested_toa_min": toa_min_ms,
            "requested_toa_max": toa_max_ms,
            "truncated": truncated,
        }
        return ChartSelection(frame=selected, meta=meta)

    if batch_index < 0:
        raise ValueError("batch_index must be non-negative")

    total = len(ordered)
    total_batches = (total + batch_size - 1) // batch_size if total else 0
    if total_batches and batch_index >= total_batches:
        raise ValueError(f"batch_index must be less than {total_batches}")
    if not total and batch_index != 0:
        raise ValueError("batch_index must be 0 for an empty dataset")

    start = batch_index * batch_size
    stop = min(start + batch_size, total)
    selected = ordered.iloc[start:stop].copy()
    meta = {
        **_base_meta(ordered),
        "view_mode": "batch",
        "batch_index": batch_index,
        "batch_size": batch_size,
        "total_batches": total_batches,
        "start_offset": start,
        "end_offset": stop - 1 if stop > start else None,
        "has_previous": batch_index > 0,
        "has_next": batch_index + 1 < total_batches,
        "matched_points": len(selected),
        "toa_min": float(selected["toa_s"].min() * 1000.0) if len(selected) else None,
        "toa_max": float(selected["toa_s"].max() * 1000.0) if len(selected) else None,
        "truncated": False,
    }
    return ChartSelection(frame=selected, meta=meta)
