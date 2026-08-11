"""Platform adapter for the chengdian2 ADPC pulse sorting algorithm.

v2: Numba required, progress file, core/metrics decoupling, atomic CSV write.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import time
import types
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


def _load_shared_units():
    shared_path = Path(__file__).resolve().parents[1] / "shared" / "units.py"
    spec = importlib.util.spec_from_file_location("_shared_units", shared_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_UNITS = _load_shared_units()


OUTPUT_COLUMNS = [
    "pulse_index", "toa_s", "rf_MHz", "pw_us", "pa_dBm",
    "doa_deg", "emitter_cluster_id", "confidence",
]

DEFAULT_THRESHOLD_CF = 1000.0
DEFAULT_THRESHOLD_PW = 0.05
DEFAULT_THRESHOLD_DOA = 1.5
DEFAULT_FRAME_TIME = 0.01
DEFAULT_CONFIDENCE = 0.85

# ── Numba: required, no silent fallback ──────────────────────────


def _require_numba():
    """Import and verify Numba.  Raise with a clear message if missing."""
    try:
        import numba  # noqa: F401
    except ImportError:
        raise RuntimeError(
            "成电二分选算法运行环境缺少 Numba。"
            "请在后端虚拟环境中执行: pip install numba"
        )
    # Pre-warm the two JIT targets so compilation cost is in the "compiling"
    # phase rather than inside the first clustering frame.
    try:
        import ClusteringandSorting as _cs
        _warm = np.zeros((3, 3), dtype=np.float64)
        _cs.compute_density(_warm, _warm, 1.0)
        _cs.compute_d_dist(_warm, _warm)
    except Exception:
        # Warm-up is best-effort; real import will surface the error later.
        pass


# ── Progress file ─────────────────────────────────────────────────


def _write_progress(
    output_dir: Path,
    *,
    phase: str,
    processed_frames: int = 0,
    total_frames: int = 0,
    elapsed_start: float | None = None,
):
    """Atomically write progress.json to output_dir."""
    elapsed = time.time() - elapsed_start if elapsed_start is not None else 0.0
    percent = (processed_frames / total_frames * 100.0) if total_frames > 0 else 0.0
    estimated_remaining = (
        (elapsed / processed_frames * (total_frames - processed_frames))
        if processed_frames > 0 and total_frames > 0
        else None
    )
    payload = {
        "phase": phase,
        "processed_frames": processed_frames,
        "total_frames": total_frames,
        "percent": round(percent, 2),
        "elapsed_seconds": round(elapsed, 1),
        "estimated_remaining_seconds": round(estimated_remaining, 1) if estimated_remaining is not None else None,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    tmp = output_dir / "progress.json.tmp"
    final = output_dir / "progress.json"
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    # Windows 上 os.replace 在目标文件被读取时会抛 PermissionError；
    # 此处竞争对象是后端状态轮询。用递增延迟重试，避免算法崩溃。
    for attempt in range(5):
        try:
            tmp.replace(final)
            break
        except PermissionError:
            time.sleep(0.01 * (attempt + 1))


# ── Helpers ────────────────────────────────────────────────────────


def _to_float(values: pd.Series) -> pd.Series:
    return pd.to_numeric(values, errors="coerce").replace([np.inf, -np.inf], np.nan)


def _first_column(df: pd.DataFrame, candidates: list[str]) -> str | None:
    normalized = {str(c).strip().lower(): c for c in df.columns}
    for candidate in candidates:
        col = normalized.get(candidate.lower())
        if col is not None:
            return col
    return None


def _prepare_native_frame(input_file: Path) -> tuple[pd.DataFrame, pd.Series | None]:
    source = pd.read_csv(input_file, encoding="utf-8-sig")
    toa_col = _first_column(source, ["toa_s", "TOA", "toa", "toa_us"])
    cf_col = _first_column(source, ["CF", "RF", "rf_MHz", "rf"])
    doa_col = _first_column(source, ["DOA", "doa_deg", "doa"])
    pw_col = _first_column(source, ["PW", "pw_us", "pw"])
    pa_col = _first_column(source, ["PA", "pa_dBm", "pa"])
    truth_col = _first_column(source, ["RadarID", "radar_id", "true_label", "emitter_id"])

    missing = [
        name
        for name, column in {
            "TOA": toa_col, "CF/RF": cf_col, "DOA": doa_col,
            "PW": pw_col, "PA": pa_col,
        }.items()
        if column is None
    ]
    if missing:
        raise ValueError(f"chengdian2 sorting input missing columns: {', '.join(missing)}")

    toa = _to_float(source[toa_col])
    cf = _to_float(source[cf_col])
    pw = _to_float(source[pw_col])

    native_toa = _UNITS.toa_to_seconds(toa, str(toa_col))
    native_cf = _UNITS.rf_to_mhz(cf, str(cf_col))
    native_pw = _UNITS.pw_to_us(pw, str(pw_col))

    native = pd.DataFrame({
        "RadarID": _to_float(source[truth_col]).fillna(0).astype(int) if truth_col else 0,
        "TOA": native_toa,
        "DOA": _to_float(source[doa_col]),
        "CF": native_cf,
        "PW": native_pw,
        "PA": _to_float(source[pa_col]),
    })
    valid = native[["TOA", "DOA", "CF", "PW", "PA"]].notna().all(axis=1)
    native = native.loc[valid].reset_index(drop=True)
    truth = native["RadarID"].copy() if truth_col else None
    return native, truth


def _native_to_platform(
    native: pd.DataFrame, cluster_ids: np.ndarray, output_path: Path, confidence: float,
) -> int:
    cf = _to_float(native["CF"])
    cf_median = cf.dropna().abs().median()
    rf_mhz = cf * 1000.0 if pd.notna(cf_median) and cf_median < 100 else cf

    toa_s = _to_float(native["TOA"])

    pw = _to_float(native["PW"])
    pw_median = pw.dropna().abs().median()
    pw_us = pw * 1_000_000.0 if pd.notna(pw_median) and pw_median < 0.01 else pw

    result = pd.DataFrame({
        "pulse_index": np.arange(len(native), dtype=np.int64),
        "toa_s": toa_s,
        "rf_MHz": rf_mhz,
        "pw_us": pw_us,
        "pa_dBm": _to_float(native["PA"]),
        "doa_deg": _to_float(native["DOA"]),
        "emitter_cluster_id": [f"EC_{int(v):03d}" for v in cluster_ids],
        "confidence": max(0.0, min(float(confidence), 1.0)),
    })
    columns = list(OUTPUT_COLUMNS)
    if "RadarID" in native.columns:
        radar_id = pd.to_numeric(native["RadarID"], errors="coerce").fillna(0).astype(int)
        if int(radar_id.abs().sum()) > 0:
            result["RadarID"] = radar_id.values
            columns.append("RadarID")
    result.loc[:, columns].to_csv(output_path, index=False, encoding="utf-8-sig")
    return int(result["emitter_cluster_id"].nunique())


def _validate_csv(output_path: Path, expected_rows: int) -> None:
    """Validate core CSV before final placement."""
    if not output_path.exists():
        raise RuntimeError("分选 CSV 写入失败：文件不存在")
    df = pd.read_csv(output_path, encoding="utf-8-sig")
    required = {"pulse_index", "toa_s", "rf_MHz", "pw_us", "pa_dBm", "doa_deg", "emitter_cluster_id"}
    missing = required - set(str(c) for c in df.columns)
    if missing:
        raise RuntimeError(f"分选 CSV 缺少必要列：{', '.join(sorted(missing))}")
    if len(df) != expected_rows:
        raise RuntimeError(
            f"分选 CSV 行数校验失败：期望 {expected_rows} 行，实际 {len(df)} 行"
        )
    if df["emitter_cluster_id"].astype(str).str.strip().eq("").all():
        raise RuntimeError("分选 CSV 校验失败：emitter_cluster_id 列全为空")


def _atomic_write_csv(df: pd.DataFrame, columns: list[str], target: Path, expected_rows: int):
    """Write CSV to temp file, validate, then atomically rename."""
    tmp = target.with_suffix(".csv.tmp")
    df.loc[:, columns].to_csv(tmp, index=False, encoding="utf-8-sig")
    _validate_csv(tmp, expected_rows)
    tmp.replace(target)


# ── Metrics (decoupled from core result) ──────────────────────────


def _evaluate(truth: pd.Series | None, cluster_ids: np.ndarray) -> dict[str, Any]:
    if truth is None:
        return {}
    valid_truth = pd.to_numeric(truth, errors="coerce").notna().to_numpy()
    if not valid_truth.any():
        return {}
    y_true = pd.to_numeric(truth[valid_truth], errors="coerce").to_numpy(dtype=np.int64)
    y_pred = cluster_ids[valid_truth]
    if np.unique(y_true).size <= 1:
        return {}
    from scipy.optimize import linear_sum_assignment
    from sklearn.metrics import adjusted_rand_score, normalized_mutual_info_score
    from sklearn.metrics.cluster import contingency_matrix

    matrix = contingency_matrix(y_true, y_pred)
    row_ind, col_ind = linear_sum_assignment(matrix.max() - matrix)
    sorting_rate = float(matrix[row_ind, col_ind].sum() / matrix.sum())
    purity = float(np.sum(np.max(matrix, axis=0)) / matrix.sum())
    return {
        "global_sorting_rate": sorting_rate,
        "global_assignment_accuracy": sorting_rate,
        "global_purity": purity,
        "global_nmi": float(normalized_mutual_info_score(y_true, y_pred)),
        "global_ari": float(adjusted_rand_score(y_true, y_pred)),
        "pred_cluster_count": int(np.unique(y_pred).size),
        "true_cluster_count": int(np.unique(y_true).size),
    }


def _mean_processed_frame_metrics(
    arrays: dict[str, np.ndarray], processed_frames: list[int],
) -> dict[str, float]:
    if not processed_frames:
        return {}
    frame_idx = np.array(processed_frames, dtype=np.int64)
    frame_purity = arrays["purity_m"][frame_idx]
    frame_ari = arrays["ARI_m"][frame_idx]
    frame_nmi = arrays["NMI_m"][frame_idx]
    frame_fmi = arrays["FMI_m"][frame_idx]
    return {
        "frame_purity_mean": float(np.mean(frame_purity)),
        "frame_ari_mean": float(np.mean(frame_ari)),
        "frame_nmi_mean": float(np.mean(frame_nmi)),
        "frame_fmi_mean": float(np.mean(frame_fmi)),
        "original_reported_purity": float(np.mean(frame_purity)),
        "purity": float(np.mean(frame_purity)),
        "accuracy": float(np.mean(frame_purity)),
        "sorting_rate": float(np.mean(frame_purity)),
        "ari": float(np.mean(frame_ari)),
        "nmi": float(np.mean(frame_nmi)),
        "fmi": float(np.mean(frame_fmi)),
    }


def _install_threshold_patch(
    module: Any, thresholds_CF: float, thresholds_PW: float, thresholds_DOA: float,
) -> None:
    def map_and_update_labels(history_stats, current_labels, current_S):
        predict_labels = np.unique(current_labels)
        current_stats = {
            pred_label: {
                "CF": current_S["mu_RF"][idx],
                "PW": current_S["mu_PW"][idx],
                "DOA": current_S["mu_DOA"][idx],
                "num": current_S["num"][idx],
            }
            for idx, pred_label in enumerate(predict_labels)
        }
        mapped_labels = current_labels.copy()
        mapped_labels, pred_labels_used = module.match_by_thresholds(
            history_stats, current_stats, current_labels,
            thresholds_CF, thresholds_PW, thresholds_DOA, mapped_labels,
        )
        new_label_counter = 1 if not history_stats else max(history_stats.keys()) + 1
        for curr_label in current_stats.keys():
            if not pred_labels_used[curr_label]:
                mapped_labels[current_labels == curr_label] = new_label_counter
                history_stats[new_label_counter] = {
                    "CF": current_stats[curr_label]["CF"],
                    "PW": current_stats[curr_label]["PW"],
                    "DOA": current_stats[curr_label]["DOA"],
                    "num": current_stats[curr_label]["num"],
                }
                new_label_counter += 1
        return mapped_labels, history_stats

    module.map_and_update_labels = map_and_update_labels


def _compute_extended_metrics(
    arrays: dict[str, np.ndarray],
    processed_frames: list[int],
    truth: pd.Series | None,
    cluster_ids: np.ndarray,
    native: pd.DataFrame,
    frame_count: int,
) -> dict[str, Any]:
    """Compute extended metrics.  Failure is non-fatal."""
    metrics: dict[str, Any] = {}
    try:
        metrics.update(_mean_processed_frame_metrics(arrays, processed_frames))
    except Exception:
        metrics["_frame_metrics_error"] = "逐帧指标计算失败"

    try:
        metrics.update(_evaluate(truth, cluster_ids))
    except Exception:
        metrics["_eval_error"] = "全局评估指标计算失败"

    metrics["rows"] = int(len(native))
    metrics["frame_count"] = int(frame_count)
    return metrics


# ── Main entry ─────────────────────────────────────────────────────


def configure_mpl_config_dir(config: dict) -> Path:
    injected = os.environ.get("MPLCONFIGDIR")
    if injected:
        return Path(injected)
    storage_root = config.get("storage_root") or os.environ.get("PDW_RECON_STORAGE_ROOT")
    if not storage_root:
        raise ValueError("MPLCONFIGDIR is not set; config['storage_root'] or PDW_RECON_STORAGE_ROOT is required")
    cache_dir = Path(storage_root) / "cache" / "matplotlib"
    cache_dir.mkdir(parents=True, exist_ok=True)
    os.environ["MPLCONFIGDIR"] = str(cache_dir)
    return cache_dir


def run(config: dict) -> dict:
    configure_mpl_config_dir(config)

    # ── Phase: preparing ────────────────────────────────────────
    plugin_dir = Path(__file__).resolve().parent
    if str(plugin_dir) not in sys.path:
        sys.path.insert(0, str(plugin_dir))

    input_file = Path(config["input_file"])
    output_dir = Path(config["output_dir"])
    params = dict(config.get("params") or {})
    output_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    algorithm_id = str(
        (config.get("algorithm") or {}).get("algorithm_id") or "chengdian2_sorting_v1"
    )

    _write_progress(output_dir, phase="preparing", elapsed_start=t0)

    # 空 CSV 防护
    source = pd.read_csv(input_file, encoding="utf-8-sig", nrows=1)
    if source.empty:
        raise ValueError("输入 CSV 无数据行，请检查文件内容")

    thresholds_CF = float(params.get("thresholds_CF", DEFAULT_THRESHOLD_CF))
    thresholds_PW = float(params.get("thresholds_PW", DEFAULT_THRESHOLD_PW))
    thresholds_DOA = float(params.get("thresholds_DOA", DEFAULT_THRESHOLD_DOA))

    # ── 固定帧长（内部策略，不再作为可编辑参数） ──
    requested_frame_time = DEFAULT_FRAME_TIME
    frame_time = requested_frame_time
    if frame_time <= 0:
        raise ValueError("frame_time must be positive")

    # ── Phase: compiling (Numba required) ───────────────────────
    _write_progress(output_dir, phase="compiling", elapsed_start=t0)
    _require_numba()

    import ClusteringandSorting as clustering_module

    _install_threshold_patch(clustering_module, thresholds_CF, thresholds_PW, thresholds_DOA)
    Sort = clustering_module.Sort

    native, truth = _prepare_native_frame(input_file)
    total_rows = len(native)
    if total_rows == 0:
        raise ValueError("输入数据有效行为零，无法执行分选")

    # ── Fixed frame sizing (restore original design) ────────────
    # 原版成电2分选使用固定 frame_time=0.01s 切帧；这里不再根据脉冲数自动缩短帧长。
    f_index = [3, 4, 2]
    t_start = float(native["TOA"].min())
    t_end = float(native["TOA"].max())
    toa_span = t_end - t_start

    frame_count = max(1, int(np.ceil(toa_span / frame_time))) if toa_span > 0 else 1

    s_state = {
        "clusterNum": None, "mu": [], "Sigma": [], "ComponentProportion": [],
        "Index": [], "dataNum": None,
        "CHI_2": None, "CHI_1": None, "CHI": None,
        "SIL_2": None, "SIL_1": None, "SIL": None,
        "mu_DOA": [], "min_DOA": [], "max_DOA": [],
        "mu_RF": [], "min_RF": [], "max_RF": [],
        "mu_PW": [], "min_PW": [], "max_PW": [],
        "num": [],
    }
    clusters_num = max(1, int(native["RadarID"].nunique()))
    history_stats: dict[int, dict[str, float]] = {}
    cluster_ids = np.zeros(len(native), dtype=np.int32)
    processed_frames: list[int] = []

    arrays = {
        "clusters_m": np.zeros(frame_count),
        "CHI_m": np.zeros(frame_count),
        "SIL_m": np.zeros(frame_count),
        "Iterations_m": np.zeros(frame_count),
        "time_m": np.zeros(frame_count),
        "precision_m": np.zeros((frame_count, clusters_num + 1)),
        "recall_m": np.zeros((frame_count, clusters_num + 1)),
        "ARI_m": np.zeros(frame_count),
        "NMI_m": np.zeros(frame_count),
        "FMI_m": np.zeros(frame_count),
        "purity_m": np.zeros(frame_count),
    }

    # ── Phase: clustering ───────────────────────────────────────
    _write_progress(
        output_dir, phase="clustering", processed_frames=0,
        total_frames=frame_count, elapsed_start=t0,
    )
    last_progress_frame = -1

    for frame_idx in range(frame_count):
        mask = (native["TOA"] >= t_start + frame_time * frame_idx) & (
            native["TOA"] < t_start + frame_time * (frame_idx + 1)
        )
        frame_indices = np.flatnonzero(mask.to_numpy())
        if frame_indices.size == 0:
            continue
        frame_df = native.iloc[frame_indices]
        if len(frame_df) < 3:
            next_id = max(history_stats.keys(), default=0) + 1
            cluster_ids[frame_indices] = next_id
            history_stats.setdefault(
                next_id, {"CF": 0.0, "PW": 0.0, "DOA": 0.0, "num": 0},
            )
            processed_frames.append(frame_idx)
        else:
            labels = Sort(
                frame_idx, frame_df, f_index, 0, history_stats, s_state,
                arrays["clusters_m"], arrays["CHI_m"], arrays["SIL_m"],
                arrays["Iterations_m"], arrays["time_m"],
                arrays["precision_m"], arrays["recall_m"],
                arrays["ARI_m"], arrays["NMI_m"], arrays["FMI_m"],
                arrays["purity_m"], None,
            )
            processed_frames.append(frame_idx)
            cluster_ids[frame_indices] = labels.astype(np.int32, copy=False)

        # Progress: every 5 frames or >1 second since last update
        if frame_idx - last_progress_frame >= 5:
            _write_progress(
                output_dir, phase="clustering",
                processed_frames=len(processed_frames), total_frames=frame_count,
                elapsed_start=t0,
            )
            last_progress_frame = frame_idx

    # Final clustering progress
    _write_progress(
        output_dir, phase="clustering",
        processed_frames=len(processed_frames), total_frames=frame_count,
        elapsed_start=t0,
    )

    # ── Phase: writing_result ───────────────────────────────────
    _write_progress(output_dir, phase="writing_result", elapsed_start=t0)

    native_output = output_dir / f"{algorithm_id}_clustered.csv"
    native_with_labels = native.copy()
    native_with_labels["dzkdgl ID"] = cluster_ids
    native_with_labels.to_csv(native_output, index=False, encoding="utf-8-sig")

    output_file = output_dir / f"{algorithm_id}_sorting_result.csv"

    # Build platform-format DataFrame, write via atomic temp file
    cf = _to_float(native["CF"])
    cf_median = cf.dropna().abs().median()
    rf_mhz = cf * 1000.0 if pd.notna(cf_median) and cf_median < 100 else cf
    toa_s = _to_float(native["TOA"])
    pw = _to_float(native["PW"])
    pw_median = pw.dropna().abs().median()
    pw_us = pw * 1_000_000.0 if pd.notna(pw_median) and pw_median < 0.01 else pw
    confidence = DEFAULT_CONFIDENCE

    result_df = pd.DataFrame({
        "pulse_index": np.arange(len(native), dtype=np.int64),
        "toa_s": toa_s,
        "rf_MHz": rf_mhz,
        "pw_us": pw_us,
        "pa_dBm": _to_float(native["PA"]),
        "doa_deg": _to_float(native["DOA"]),
        "emitter_cluster_id": [f"EC_{int(v):03d}" for v in cluster_ids],
        "confidence": max(0.0, min(float(confidence), 1.0)),
    })
    write_columns = list(OUTPUT_COLUMNS)
    if "RadarID" in native.columns:
        radar_id = pd.to_numeric(native["RadarID"], errors="coerce").fillna(0).astype(int)
        if int(radar_id.abs().sum()) > 0:
            result_df["RadarID"] = radar_id.values
            write_columns.append("RadarID")

    clusters_found = int(result_df["emitter_cluster_id"].nunique())
    _atomic_write_csv(result_df, write_columns, output_file, len(native))

    # ── Core metrics (always present) ────────────────────────────
    core_metrics = {
        "rows": int(len(native)),
        "clusters_found": clusters_found,
        "cluster_count": clusters_found,
        "frame_time": frame_time,
        "frame_count": int(frame_count),
        "requested_frame_time": requested_frame_time,
        "frame_time_auto_adjusted": False,
        "avg_pulses_per_frame": round(len(native) / frame_count, 1) if frame_count else 0,
        "thresholds_CF": thresholds_CF,
        "thresholds_PW": thresholds_PW,
        "thresholds_DOA": thresholds_DOA,
        "confidence": confidence,
        "native_clustered_file": str(native_output),
        "direct_program_run": True,
    }

    # ── Core result.json (always written, even if metrics fail) ──
    core_result = {
        "output_file": str(output_file),
        "native_output_file": str(native_output),
        "clusters_found": clusters_found,
    }
    (output_dir / "result.json").write_text(
        json.dumps(core_result, ensure_ascii=False), encoding="utf-8",
    )

    # ── Phase: computing_metrics (non-fatal) ─────────────────────
    _write_progress(output_dir, phase="computing_metrics", elapsed_start=t0)

    metrics_status = "complete"
    metrics_error: str | None = None
    extended: dict[str, Any] = {}

    try:
        extended = _compute_extended_metrics(
            arrays, processed_frames, truth, cluster_ids, native, frame_count,
        )
    except Exception as exc:
        metrics_status = "partial"
        metrics_error = f"{type(exc).__name__}: {exc}"
        # Write full traceback to log so operators can diagnose
        import traceback
        (output_dir / "metrics_error.log").write_text(
            traceback.format_exc(), encoding="utf-8",
        )

    all_metrics = {**core_metrics, **extended}
    if metrics_status == "partial":
        all_metrics["metrics_status"] = "partial"
        all_metrics["metrics_error"] = metrics_error
    else:
        all_metrics["metrics_status"] = "complete"

    (output_dir / "metrics.json").write_text(
        json.dumps(all_metrics, ensure_ascii=False, indent=2), encoding="utf-8",
    )

    # ── Final progress ──────────────────────────────────────────
    _write_progress(output_dir, phase="completed", elapsed_start=t0)

    result = {
        "output_file": str(output_file),
        "native_output_file": str(native_output),
        "clusters_found": clusters_found,
        "metrics_file": str(output_dir / "metrics.json"),
    }
    if metrics_status == "partial":
        result["metrics_status"] = "partial"
        result["metrics_error"] = metrics_error

    return result


def _read_platform_config(max_bytes: int = 10 * 1024 * 1024) -> dict[str, Any]:
    """Read one bounded JSON payload from fd 0 for standalone adapter debugging."""
    raw = os.read(0, max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError("stdin JSON payload exceeds 10MiB limit")
    if not raw.strip():
        raise ValueError("stdin JSON payload is empty")
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("stdin JSON payload must be an object")
    return payload


if __name__ == "__main__":
    result = run(_read_platform_config())
    print(json.dumps(result, ensure_ascii=False))
