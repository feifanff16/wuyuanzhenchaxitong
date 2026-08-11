"""Platform adapter for PDW scene-structure cleaning.

This adapter keeps the platform contract (`standard_pdw.csv` in, cleaned/noise
CSV out) and implements the original scene-structure cleaner from 项目1:

1. Sort pulses by TOA.
2. Bucket every pulse by coarse DOA + log(PW) + log(PA).
3. Compute the nearest TOA gap to a previous/next pulse in the same bucket.
4. Remove structurally isolated pulses plus a few obvious PA/PW tails.

The platform standardizes PW to microseconds (`pw_us`), while the original code
used seconds (`PW`), so PW thresholds are expressed in us here.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd


REQUIRED_COLUMNS = ["pulse_index", "toa_s", "rf_MHz", "pw_us", "pa_dBm", "doa_deg"]
NOISE_TRUTH_COLUMNS = ["is_noise", "noise", "noise_flag", "noise_label", "isNoise"]


DEFAULT_PARAMS = {
    "structureGapThreshold": 0.0030764348999999798,
    "doaBinDeg": 0.9,
    "logPwBin": 0.065,
    "logPaBin": 0.055,
    "paLowThreshold": 0.03,
    "pwLowThresholdUs": 0.75,
    "pwHighThresholdUs": 30.0,
    "outlier_z_cutoff": None,
}


def _numeric(df: pd.DataFrame, column: str) -> pd.Series:
    return pd.to_numeric(df[column], errors="coerce").replace([np.inf, -np.inf], np.nan)


def _robust_z(values: pd.Series) -> pd.Series:
    numeric = pd.to_numeric(values, errors="coerce")
    median = numeric.median()
    mad = (numeric - median).abs().median()
    if not np.isfinite(mad) or mad <= 0:
        std = numeric.std()
        scale = std if np.isfinite(std) and std > 0 else 1.0
    else:
        scale = 1.4826 * mad
    return (numeric - median).abs() / scale


def _float_param(params: dict, name: str, default: float | None) -> float | None:
    value = params.get(name, default)
    if value is None or value == "":
        return None
    return float(value)


def _first_column(df: pd.DataFrame, candidates: list[str]) -> str | None:
    normalized = {str(column).strip().lower(): column for column in df.columns}
    for candidate in candidates:
        column = normalized.get(candidate.lower())
        if column is not None:
            return column
    return None


def _noise_truth_mask(df: pd.DataFrame) -> tuple[pd.Series | None, str | None]:
    """Return a boolean mask for known true-noise rows when labels exist."""
    column = _first_column(df, NOISE_TRUTH_COLUMNS)
    if column is None:
        return None, None

    raw = df[column]
    numeric = pd.to_numeric(raw, errors="coerce")
    if numeric.notna().any():
        return numeric.fillna(0).astype(float) > 0, column

    text = raw.astype(str).str.strip().str.lower()
    truth_values = {"1", "true", "yes", "y", "noise", "noisy", "噪声"}
    return text.isin(truth_values), column


def _build_bucket_key(
    *,
    doa_deg: pd.Series,
    pw_us: pd.Series,
    pa: pd.Series,
    doa_bin_deg: float,
    log_pw_bin: float,
    log_pa_bin: float,
) -> np.ndarray:
    doa = pd.to_numeric(doa_deg, errors="coerce").to_numpy(dtype=np.float64)
    pw = pd.to_numeric(pw_us, errors="coerce").to_numpy(dtype=np.float64)
    pa_values = pd.to_numeric(pa, errors="coerce").to_numpy(dtype=np.float64)

    doa_bin = np.floor((doa + 180.0) / max(doa_bin_deg, 1e-12)).astype(np.int64)
    # Original code used log1p(PW_seconds * 1e6). Platform PW is already us.
    pw_bin = np.floor(np.log1p(np.maximum(pw, 0.0)) / max(log_pw_bin, 1e-12)).astype(np.int64)
    pa_bin = np.floor(np.log1p(np.maximum(pa_values, 0.0)) / max(log_pa_bin, 1e-12)).astype(np.int64)
    return doa_bin * 10000 + pw_bin * 100 + pa_bin


def _nearest_same_bucket_gap(toa_s: pd.Series, bucket_key: np.ndarray, missing_gap_fill: float = 1e9) -> np.ndarray:
    toa = pd.to_numeric(toa_s, errors="coerce").to_numpy(dtype=np.float64)
    prev_gap = np.full(len(toa), np.inf, dtype=np.float64)
    next_gap = np.full(len(toa), np.inf, dtype=np.float64)
    last_index: dict[int, int] = {}

    for idx, key in enumerate(bucket_key):
        previous = last_index.get(int(key))
        if previous is not None:
            prev_gap[idx] = toa[idx] - toa[previous]
        last_index[int(key)] = idx

    last_index.clear()
    for idx in range(len(toa) - 1, -1, -1):
        following = last_index.get(int(bucket_key[idx]))
        if following is not None:
            next_gap[idx] = toa[following] - toa[idx]
        last_index[int(bucket_key[idx])] = idx

    gap = np.minimum(prev_gap, next_gap)
    gap[~np.isfinite(gap)] = missing_gap_fill
    return gap


def _pa_low_rule(pa: pd.Series, threshold: float | None) -> tuple[pd.Series, bool]:
    """Apply original PA low rule only when PA looks like non-negative amplitude."""
    numeric = pd.to_numeric(pa, errors="coerce")
    if threshold is None:
        return pd.Series(False, index=pa.index), False
    non_na = numeric.dropna()
    if non_na.empty:
        return pd.Series(False, index=pa.index), False
    negative_ratio = float((non_na < 0).mean())
    if negative_ratio > 0.5:
        return pd.Series(False, index=pa.index), False
    return numeric <= threshold, True


def run(config: dict) -> dict:
    input_file = Path(config["input_file"])
    output_dir = Path(config["output_dir"])
    params = {**DEFAULT_PARAMS, **dict(config.get("params") or {})}
    output_dir.mkdir(parents=True, exist_ok=True)

    df = pd.read_csv(input_file, encoding="utf-8-sig")
    if df.empty:
        raise ValueError("输入 CSV 无数据行，请检查文件内容")
    missing = [column for column in REQUIRED_COLUMNS if column not in df.columns]
    if missing:
        raise ValueError(f"pdw_cleaning input missing columns: {', '.join(missing)}")

    work = df.copy().sort_values("toa_s", kind="mergesort").reset_index(drop=True)
    valid_mask = pd.Series(True, index=work.index)
    for column in REQUIRED_COLUMNS:
        work[column] = _numeric(work, column)
        valid_mask &= work[column].notna()

    gap_threshold = _float_param(params, "structureGapThreshold", DEFAULT_PARAMS["structureGapThreshold"])
    doa_bin_deg = float(params.get("doaBinDeg", DEFAULT_PARAMS["doaBinDeg"]))
    log_pw_bin = float(params.get("logPwBin", DEFAULT_PARAMS["logPwBin"]))
    log_pa_bin = float(params.get("logPaBin", DEFAULT_PARAMS["logPaBin"]))
    pa_low_threshold = _float_param(params, "paLowThreshold", DEFAULT_PARAMS["paLowThreshold"])
    pw_low_threshold_us = _float_param(params, "pwLowThresholdUs", DEFAULT_PARAMS["pwLowThresholdUs"])
    pw_high_threshold_us = _float_param(params, "pwHighThresholdUs", DEFAULT_PARAMS["pwHighThresholdUs"])

    bucket_key = _build_bucket_key(
        doa_deg=work["doa_deg"],
        pw_us=work["pw_us"],
        pa=work["pa_dBm"],
        doa_bin_deg=doa_bin_deg,
        log_pw_bin=log_pw_bin,
        log_pa_bin=log_pa_bin,
    )
    structure_gap = _nearest_same_bucket_gap(work["toa_s"], bucket_key)

    structure_flag = (
        pd.Series(structure_gap, index=work.index) > gap_threshold
        if gap_threshold is not None and gap_threshold > 0 and len(work) > 3
        else pd.Series(False, index=work.index)
    )
    pa_flag, pa_rule_active = _pa_low_rule(work["pa_dBm"], pa_low_threshold)
    pw_low_flag = (
        work["pw_us"] <= pw_low_threshold_us
        if pw_low_threshold_us is not None
        else pd.Series(False, index=work.index)
    )
    pw_high_flag = (
        work["pw_us"] >= pw_high_threshold_us
        if pw_high_threshold_us is not None
        else pd.Series(False, index=work.index)
    )
    noise_mask = structure_flag | pa_flag | pw_low_flag | pw_high_flag

    outlier_cutoff = _float_param(params, "outlier_z_cutoff", DEFAULT_PARAMS["outlier_z_cutoff"])
    if outlier_cutoff is not None and outlier_cutoff > 0:
        for column in ["rf_MHz", "pw_us", "pa_dBm", "doa_deg"]:
            noise_mask |= _robust_z(work[column]).fillna(outlier_cutoff + 1) > outlier_cutoff

    valid_mask &= ~noise_mask
    structure_score = (
        structure_gap / max(gap_threshold, 1e-12)
        if gap_threshold is not None and gap_threshold > 0
        else np.zeros(len(work), dtype=np.float64)
    )
    pa_score = (
        np.clip((pa_low_threshold - work["pa_dBm"]) / max(pa_low_threshold, 1e-12), 0.0, None)
        if pa_low_threshold is not None and pa_rule_active
        else np.zeros(len(work), dtype=np.float64)
    )
    pw_low_score = (
        np.clip((pw_low_threshold_us - work["pw_us"]) / max(pw_low_threshold_us, 1e-12), 0.0, None)
        if pw_low_threshold_us is not None
        else np.zeros(len(work), dtype=np.float64)
    )
    pw_high_score = (
        np.clip((work["pw_us"] - pw_high_threshold_us) / max(pw_high_threshold_us, 1e-12), 0.0, None)
        if pw_high_threshold_us is not None
        else np.zeros(len(work), dtype=np.float64)
    )
    work["structure_gap"] = structure_gap.astype(np.float64)
    work["anomaly_score"] = np.maximum.reduce(
        [
            np.asarray(structure_score, dtype=np.float64),
            np.asarray(pa_score, dtype=np.float64),
            np.asarray(pw_low_score, dtype=np.float64),
            np.asarray(pw_high_score, dtype=np.float64),
        ]
    ).astype(np.float32)
    work["is_noise"] = (~valid_mask).astype(np.int32)
    work["keep_flag"] = valid_mask.astype(np.int32)

    clean_df = work.loc[valid_mask].copy()
    noise_df = work.loc[~valid_mask].copy()

    output_file = output_dir / "clean_result.csv"
    noise_file = output_dir / "noise.csv"
    clean_df.to_csv(output_file, index=False, encoding="utf-8-sig")
    noise_df.to_csv(noise_file, index=False, encoding="utf-8-sig")

    total = int(len(work))
    clean_count = int(len(clean_df))
    noise_count = int(len(noise_df))
    truth_noise_mask, truth_column = _noise_truth_mask(df)
    if truth_noise_mask is not None:
        truth_noise_mask = df.assign(_truth=truth_noise_mask.values).sort_values(
            "toa_s", kind="mergesort"
        ).reset_index(drop=True)["_truth"].fillna(False).astype(bool)
        truth_real_mask = ~truth_noise_mask
        total_noise_rows = int(truth_noise_mask.sum())
        total_real_rows = int(truth_real_mask.sum())
        cleaned_noise_rows = int((~valid_mask & truth_noise_mask).sum())
        retained_real_rows = int((valid_mask & truth_real_mask).sum())
        noise_cleaning_rate = cleaned_noise_rows / total_noise_rows if total_noise_rows else 0.0
        real_data_retention_rate = retained_real_rows / total_real_rows if total_real_rows else 0.0
    else:
        total_noise_rows = None
        total_real_rows = None
        cleaned_noise_rows = None
        retained_real_rows = None
        noise_cleaning_rate = noise_count / total if total else 0.0
        real_data_retention_rate = clean_count / total if total else 0.0

    metrics = {
        "total_rows": total,
        "clean_rows": clean_count,
        "noise_rows": noise_count,
        "truth_noise_column": truth_column,
        "ground_truth_available": truth_noise_mask is not None,
        "total_noise_rows": total_noise_rows,
        "total_real_rows": total_real_rows,
        "cleaned_noise_rows": cleaned_noise_rows,
        "retained_real_rows": retained_real_rows,
        "noise_cleaning_rate": noise_cleaning_rate,
        "real_data_retention_rate": real_data_retention_rate,
        "cleaning_rate": noise_cleaning_rate,
        "completeness": real_data_retention_rate,
        "method": "scene_structure",
        "params": {
            "structureGapThreshold": gap_threshold,
            "doaBinDeg": doa_bin_deg,
            "logPwBin": log_pw_bin,
            "logPaBin": log_pa_bin,
            "paLowThreshold": pa_low_threshold,
            "pwLowThresholdUs": pw_low_threshold_us,
            "pwHighThresholdUs": pw_high_threshold_us,
            "outlier_z_cutoff": outlier_cutoff,
            "paLowRuleActive": pa_rule_active,
        },
    }
    metrics_path = output_dir / "metrics.json"
    metrics_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "output_file": str(output_file),
        "noise_file": str(noise_file),
        "metrics_file": str(metrics_path),
    }


if __name__ == "__main__":
    raise SystemExit("This adapter is intended to be called by the platform plugin runner.")
