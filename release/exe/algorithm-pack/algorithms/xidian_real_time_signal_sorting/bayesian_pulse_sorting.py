from __future__ import annotations

import argparse
import os
import warnings
from dataclasses import dataclass
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "8")
os.environ.setdefault("LOKY_MAX_CPU_COUNT", "8")

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment
from scipy.spatial.distance import cdist
from sklearn.cluster import MiniBatchKMeans
from sklearn.mixture import BayesianGaussianMixture
from sklearn.metrics import (
    adjusted_rand_score,
    calinski_harabasz_score,
    davies_bouldin_score,
    normalized_mutual_info_score,
)
from sklearn.metrics.cluster import contingency_matrix
from sklearn.exceptions import ConvergenceWarning


PDW_COLUMNS = ["TOA", "CF", "DOA", "PA", "PW"]
LABEL_COLUMN = "emitter_id"
DATASET_DIR = Path(__file__).resolve().parent / "dataset"


@dataclass
class SortingConfig:
    output_dir: Path
    coarse_cluster_count: int = 32
    coarse_rhythm_weight: float = 0.0
    coarse_fit_sample_size: int = 120000
    bgm_sample_size: int = 18000
    bgm_max_components: int = 12
    bgm_max_iter: int = 180
    predict_chunk_size: int = 250000
    min_component_ratio: float = 0.002
    graph_merge_rounds: int = 2
    graph_min_merge_fraction: float = 0.06
    graph_neighbor_k: int = 6
    graph_edge_threshold: float = 0.58
    bayes_merge_weight: float = 0.12
    global_merge_distance_factor: float = 1.2
    global_merge_small_cluster_size: int = 1200
    temporal_hist_bins: int = 10
    group_min_compatibility: float = 0.55
    max_dispersion_growth: float = 1.45
    max_conflict_fraction: float = 0.10
    reassignment_top_k: int = 3
    reassignment_margin: float = 0.12
    reassignment_min_cluster_size: int = 400
    auto_search_enabled: bool = True
    auto_search_sample_size: int = 120000
    auto_search_windows: int = 3
    auto_search_replicates: int = 3
    random_state: int = 42


@dataclass
class PipelineDiagnostics:
    coarse_cluster_count: int
    bayesian_cluster_count: int
    merged_cluster_count: int
    final_cluster_count: int
    merge_diagnostics: tuple = ()


def with_updates(config: SortingConfig, **updates: object) -> SortingConfig:
    return SortingConfig(**{**config.__dict__, **updates})


def universal_sorting_config(config: SortingConfig) -> SortingConfig:
    return with_updates(
        config,
        coarse_cluster_count=48,
        graph_edge_threshold=0.59,
        global_merge_distance_factor=1.2,
        bayes_merge_weight=0.15,
        group_min_compatibility=0.55,
        max_dispersion_growth=1.45,
        max_conflict_fraction=0.10,
    )


def default_dataset_paths() -> list[Path]:
    if not DATASET_DIR.exists():
        return []
    return sorted(path for path in DATASET_DIR.glob("*.csv") if path.is_file())


def parse_args() -> argparse.Namespace:
    default_inputs = [str(path) for path in default_dataset_paths()]
    parser = argparse.ArgumentParser(
        description="Three-stage radar pulse sorting: coarse grouping + local Bayesian clustering + global cluster merging."
    )
    parser.add_argument(
        "--inputs",
        nargs="*",
        default=default_inputs,
        help="CSV paths to process. Defaults to all CSV files under the local dataset folder.",
    )
    parser.add_argument(
        "--output-dir",
        default="outputs",
        help="Directory used to store cluster assignments and summary metrics.",
    )
    parser.add_argument(
        "--sample-size",
        type=int,
        default=18000,
        help="Maximum number of samples used to fit each local Bayesian mixture.",
    )
    parser.add_argument(
        "--max-components",
        type=int,
        default=12,
        help="Upper bound of Bayesian mixture components inside each coarse cluster.",
    )
    parser.add_argument(
        "--max-rows",
        type=int,
        default=0,
        help="Optional debug cap. When > 0 only the first N rows of each CSV are processed.",
    )
    parser.add_argument(
        "--graph-rounds",
        type=int,
        default=2,
        help="Number of hierarchical graph-merge rounds.",
    )
    parser.add_argument(
        "--graph-min-merge-fraction",
        type=float,
        default=0.06,
        help="Stop hierarchical graph merging when a round merges less than this fraction of current clusters.",
    )
    parser.add_argument(
        "--graph-edge-threshold",
        type=float,
        default=None,
        help="Minimum edge weight used by graph-based cluster merging. Defaults to the universal profile value.",
    )
    parser.add_argument(
        "--disable-auto-search",
        action="store_true",
        help="Disable unsupervised automatic parameter search and use the fixed universal parameters directly.",
    )
    return parser.parse_args()


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def read_dataset(csv_path: Path, max_rows: int = 0) -> pd.DataFrame:
    usecols = PDW_COLUMNS + [LABEL_COLUMN]
    df = pd.read_csv(csv_path, usecols=usecols, nrows=max_rows or None)
    for col in PDW_COLUMNS:
        df[col] = pd.to_numeric(df[col], errors="coerce").astype(np.float32)
    df[LABEL_COLUMN] = pd.to_numeric(df[LABEL_COLUMN], errors="coerce").fillna(-1).astype(np.int32)
    df = df.dropna(subset=PDW_COLUMNS).reset_index(drop=True)
    return df


def build_model_features(df: pd.DataFrame, enhanced_toa: bool = False) -> np.ndarray:
    toa = df["TOA"].to_numpy(dtype=np.float64, copy=False)
    cf = df["CF"].to_numpy(dtype=np.float64, copy=False)
    doa = df["DOA"].to_numpy(dtype=np.float64, copy=False)
    pa = df["PA"].to_numpy(dtype=np.float64, copy=False)
    pw = df["PW"].to_numpy(dtype=np.float64, copy=False)

    toa_gap = np.diff(toa, prepend=toa[0])
    if len(toa_gap) > 1:
        fallback = np.median(toa_gap[1 : min(len(toa_gap), 2048)])
    else:
        fallback = 0.0
    toa_gap[0] = fallback
    toa_gap = np.clip(toa_gap, 0.0, None)
    log_gap = np.log1p(toa_gap * 1e6)

    if enhanced_toa:
        features = np.column_stack(
            [
                log_gap,
                np.convolve(log_gap, np.ones(5, dtype=np.float64) / 5.0, mode="same"),
                np.abs(log_gap - np.convolve(log_gap, np.ones(5, dtype=np.float64) / 5.0, mode="same")),
                np.log10(np.clip(cf, 1.0, None)),
                doa / 180.0,
                np.log1p(np.clip(pa, 0.0, None)),
                np.log1p(np.clip(pw, 0.0, None) * 1e9),
            ]
        )
    else:
        features = np.column_stack(
            [
                log_gap,
                np.log10(np.clip(cf, 1.0, None)),
                doa / 180.0,
                np.log1p(np.clip(pa, 0.0, None)),
                np.log1p(np.clip(pw, 0.0, None) * 1e9),
            ]
        )
    return features.astype(np.float32, copy=False)


def build_cluster_temporal_features(
    toa: np.ndarray,
    inverse: np.ndarray,
    cluster_count: int,
    bins: int,
) -> tuple[np.ndarray, np.ndarray]:
    temporal_stats = np.zeros((cluster_count, 5), dtype=np.float32)
    temporal_hists = np.zeros((cluster_count, bins), dtype=np.float32)
    hist_edges = np.linspace(0.0, 8.0, bins + 1)

    for idx in range(cluster_count):
        cluster_toa = np.sort(toa[inverse == idx])
        if cluster_toa.size < 4:
            continue

        gaps = np.diff(cluster_toa)
        gaps = np.clip(gaps, 0.0, None)
        log_gaps = np.log1p(gaps * 1e6)

        temporal_stats[idx, 0] = float(np.median(log_gaps))
        temporal_stats[idx, 1] = float(np.quantile(log_gaps, 0.75) - np.quantile(log_gaps, 0.25))
        temporal_stats[idx, 2] = float(np.std(log_gaps))
        if log_gaps.size > 1:
            temporal_stats[idx, 3] = float(np.mean(np.abs(np.diff(log_gaps))))
            temporal_stats[idx, 4] = float(np.corrcoef(log_gaps[:-1], log_gaps[1:])[0, 1]) if log_gaps.size > 4 else 0.0

        hist, _ = np.histogram(log_gaps, bins=hist_edges)
        if hist.sum() > 0:
            temporal_hists[idx] = hist.astype(np.float32) / hist.sum()

    temporal_stats = np.nan_to_num(temporal_stats, nan=0.0, posinf=0.0, neginf=0.0)
    return temporal_stats, temporal_hists


def gaussian_compatibility_score(
    mean_a: np.ndarray,
    var_a: np.ndarray,
    mean_b: np.ndarray,
    var_b: np.ndarray,
) -> float:
    combined_var = 0.5 * (var_a + var_b)
    combined_var = np.maximum(combined_var, 1e-4)
    mean_term = 0.125 * np.mean(((mean_a - mean_b) ** 2) / combined_var)
    var_term = 0.5 * np.mean(np.log(combined_var) - 0.5 * np.log(np.maximum(var_a, 1e-4)) - 0.5 * np.log(np.maximum(var_b, 1e-4)))
    distance = float(np.clip(mean_term + var_term, 0.0, 8.0))
    return float(np.exp(-distance))


def build_auto_search_sample(
    df: pd.DataFrame,
    config: SortingConfig,
    *,
    phase: float = 0.0,
    sample_size: int | None = None,
) -> tuple[pd.DataFrame, list[tuple[int, int]]]:
    target_sample_size = sample_size or config.auto_search_sample_size
    if len(df) <= target_sample_size:
        return df.reset_index(drop=True), [(0, len(df))]

    window_count = max(1, config.auto_search_windows)
    base_window = max(8000, target_sample_size // window_count)
    window_lengths = [base_window] * window_count
    remainder = max(0, target_sample_size - base_window * window_count)
    for idx in range(remainder):
        window_lengths[idx % window_count] += 1

    max_start = max(0, len(df) - max(window_lengths))
    offset_span = max(1, max_start // max(window_count * 2, 1))
    offset = int(round(np.clip(phase, 0.0, 1.0) * offset_span))
    start_positions = np.clip(
        np.linspace(0, max_start, window_count, dtype=np.int64) + offset,
        0,
        max_start,
    )
    pieces: list[pd.DataFrame] = []
    segment_slices: list[tuple[int, int]] = []
    cursor = 0
    for start, length in zip(start_positions, window_lengths):
        end = min(int(start) + int(length), len(df))
        piece = df.iloc[int(start) : end]
        pieces.append(piece)
        next_cursor = cursor + len(piece)
        segment_slices.append((cursor, next_cursor))
        cursor = next_cursor
    sample = pd.concat(pieces, axis=0, ignore_index=True)
    if len(sample) > target_sample_size:
        stride = max(1, len(sample) // target_sample_size)
        sample = sample.iloc[::stride].head(target_sample_size).reset_index(drop=True)
        segment_slices = [(0, len(sample))]
    return sample, segment_slices


def build_auto_search_samples(
    df: pd.DataFrame,
    config: SortingConfig,
) -> list[tuple[pd.DataFrame, list[tuple[int, int]]]]:
    if not config.auto_search_enabled:
        return [(df, [(0, len(df))])]

    replicate_count = max(1, config.auto_search_replicates)
    if len(df) <= config.auto_search_sample_size or replicate_count == 1:
        return [build_auto_search_sample(df, config)]

    per_replicate_size = max(36000, config.auto_search_sample_size // replicate_count)
    phases = np.linspace(0.0, 1.0, replicate_count, endpoint=False)
    return [
        build_auto_search_sample(
            df,
            config,
            phase=float(phase),
            sample_size=per_replicate_size,
        )
        for phase in phases
    ]


def auto_search_candidates(config: SortingConfig) -> list[SortingConfig]:
    candidates = [
        config,
        with_updates(
            config,
            coarse_cluster_count=56,
            graph_edge_threshold=0.61,
            global_merge_distance_factor=1.16,
            bayes_merge_weight=0.17,
        ),
        with_updates(
            config,
            coarse_cluster_count=64,
            graph_edge_threshold=0.63,
            global_merge_distance_factor=1.12,
            bayes_merge_weight=0.19,
        ),
        with_updates(
            config,
            coarse_cluster_count=60,
            graph_edge_threshold=0.60,
            global_merge_distance_factor=1.14,
            bayes_merge_weight=0.18,
        ),
        with_updates(
            config,
            coarse_cluster_count=48,
            graph_edge_threshold=0.57,
            global_merge_distance_factor=1.24,
            bayes_merge_weight=0.12,
        ),
        with_updates(
            config,
            coarse_cluster_count=56,
            graph_edge_threshold=0.61,
            global_merge_distance_factor=1.16,
            bayes_merge_weight=0.17,
            coarse_rhythm_weight=0.18,
        ),
        with_updates(
            config,
            coarse_cluster_count=64,
            graph_edge_threshold=0.63,
            global_merge_distance_factor=1.12,
            bayes_merge_weight=0.19,
            coarse_rhythm_weight=0.26,
        ),
    ]

    deduped: list[SortingConfig] = []
    seen: set[tuple[int, float, float, float, float]] = set()
    for candidate in candidates:
        normalized = with_updates(
            candidate,
            coarse_cluster_count=int(np.clip(candidate.coarse_cluster_count, 32, 72)),
            coarse_rhythm_weight=float(np.clip(candidate.coarse_rhythm_weight, 0.0, 0.32)),
            graph_edge_threshold=float(np.clip(candidate.graph_edge_threshold, 0.54, 0.75)),
            global_merge_distance_factor=float(np.clip(candidate.global_merge_distance_factor, 1.08, 1.28)),
            bayes_merge_weight=float(np.clip(candidate.bayes_merge_weight, 0.08, 0.22)),
        )
        key = (
            normalized.coarse_cluster_count,
            round(normalized.coarse_rhythm_weight, 4),
            round(normalized.graph_edge_threshold, 4),
            round(normalized.global_merge_distance_factor, 4),
            round(normalized.bayes_merge_weight, 4),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(normalized)
    return deduped


def run_pipeline_from_features(
    features: np.ndarray,
    toa: np.ndarray,
    config: SortingConfig,
) -> tuple[np.ndarray, PipelineDiagnostics]:
    coarse_ids = coarse_partition(features, config)
    bayesian_ids = fit_bayesian_subclusters(features, coarse_ids, config)
    merged_ids, merge_diags = merge_global_clusters(features, toa, bayesian_ids, config)
    cluster_ids = reassign_boundary_samples(features, merged_ids, config)
    diagnostics = PipelineDiagnostics(
        coarse_cluster_count=int(np.unique(coarse_ids).size),
        bayesian_cluster_count=int(np.unique(bayesian_ids).size),
        merged_cluster_count=int(np.unique(merged_ids).size),
        final_cluster_count=int(np.unique(cluster_ids).size),
        merge_diagnostics=merge_diags,
    )
    return cluster_ids, diagnostics


def downsample_for_internal_metrics(
    features: np.ndarray,
    cluster_ids: np.ndarray,
    limit: int = 60000,
) -> tuple[np.ndarray, np.ndarray]:
    if len(features) <= limit:
        return features, cluster_ids
    stride = max(1, len(features) // limit)
    sample_idx = np.arange(0, len(features), stride, dtype=np.int64)[:limit]
    return features[sample_idx], cluster_ids[sample_idx]


def internal_cluster_quality(
    features: np.ndarray,
    toa: np.ndarray,
    cluster_ids: np.ndarray,
    diagnostics: PipelineDiagnostics,
    config: SortingConfig,
) -> float:
    unique_ids, inverse = np.unique(cluster_ids, return_inverse=True)
    cluster_count = unique_ids.size
    if cluster_count < 2 or cluster_count >= len(features):
        return -1e9

    score_features, score_labels = downsample_for_internal_metrics(
        robust_standardize(features),
        inverse,
    )
    try:
        ch_score = float(calinski_harabasz_score(score_features, score_labels))
    except ValueError:
        ch_score = 0.0
    try:
        db_score = float(davies_bouldin_score(score_features, score_labels))
    except ValueError:
        db_score = 10.0
    ch_score = float(np.nan_to_num(ch_score, nan=0.0, posinf=0.0, neginf=0.0))
    db_score = float(np.nan_to_num(db_score, nan=10.0, posinf=10.0, neginf=10.0))

    counts = np.bincount(inverse).astype(np.int32)
    proportions = counts / counts.sum()
    entropy = float(
        -np.sum(proportions * np.log(np.maximum(proportions, 1e-12))) / np.log(max(cluster_count, 2))
    )
    tiny_threshold = max(24, int(0.0008 * len(cluster_ids)))
    tiny_fraction = float(counts[counts < tiny_threshold].sum() / max(len(cluster_ids), 1))
    dominant_ratio = float(counts.max() / max(len(cluster_ids), 1))

    temporal_stats, _ = build_cluster_temporal_features(
        toa,
        inverse,
        cluster_count,
        config.temporal_hist_bins,
    )
    valid_clusters = counts >= 50
    if np.any(valid_clusters):
        temporal_dispersion = float(
            np.mean(temporal_stats[valid_clusters, 1] + 0.5 * temporal_stats[valid_clusters, 2])
        )
    else:
        temporal_dispersion = float(np.mean(temporal_stats[:, 1] + 0.5 * temporal_stats[:, 2]))

    merge_ratio = diagnostics.final_cluster_count / max(diagnostics.bayesian_cluster_count, 1)
    collapse_penalty = max(0.0, 0.50 - merge_ratio) * 4.0
    fragmentation_penalty = max(0.0, merge_ratio - 0.94) * 2.0
    dominant_penalty = max(0.0, dominant_ratio - 0.18) * 1.8

    score = float(
        1.6 * np.log1p(max(ch_score, 0.0))
        - 1.2 * db_score
        + 0.45 * entropy
        - 1.4 * tiny_fraction
        - 0.35 * temporal_dispersion
        - dominant_penalty
        - collapse_penalty
        - fragmentation_penalty
    )
    return float(np.nan_to_num(score, nan=-1e9, posinf=-1e9, neginf=-1e9))


def candidate_complexity_penalty(
    candidate: SortingConfig,
    base_config: SortingConfig,
) -> float:
    coarse_penalty = max(0.0, candidate.coarse_cluster_count - base_config.coarse_cluster_count) / 16.0
    rhythm_penalty = max(0.0, candidate.coarse_rhythm_weight - base_config.coarse_rhythm_weight) * 1.8
    edge_penalty = max(0.0, candidate.graph_edge_threshold - base_config.graph_edge_threshold) * 2.8
    distance_penalty = max(0.0, base_config.global_merge_distance_factor - candidate.global_merge_distance_factor) * 3.2
    bayes_penalty = max(0.0, candidate.bayes_merge_weight - base_config.bayes_merge_weight) * 3.0
    return float(0.22 * coarse_penalty + rhythm_penalty + edge_penalty + distance_penalty + bayes_penalty)


def select_auto_config(
    df: pd.DataFrame,
    config: SortingConfig,
) -> tuple[SortingConfig, float, int]:
    if not config.auto_search_enabled:
        return config, float("nan"), 0

    search_samples = build_auto_search_samples(df, config)
    search_rows = int(sum(len(sample_df) for sample_df, _ in search_samples))

    best_config = config
    best_score = -1e9
    best_tiebreak = (1e9, 1e9)
    candidate_stats: list[dict[str, float | int | SortingConfig]] = []
    for candidate in auto_search_candidates(config):
        sample_scores: list[float] = []
        sample_combined_scores: list[float] = []
        sample_final_cluster_counts: list[int] = []
        for sample_df, segment_slices in search_samples:
            features = build_model_features(sample_df, enhanced_toa=False)
            toa = sample_df["TOA"].to_numpy(dtype=np.float64, copy=False)
            cluster_ids, diagnostics = run_pipeline_from_features(features, toa, candidate)
            combined_score = internal_cluster_quality(features, toa, cluster_ids, diagnostics, candidate)
            segment_scores: list[float] = []
            for start, end in segment_slices:
                if (end - start) < 2000:
                    continue
                segment_features = features[start:end]
                segment_toa = toa[start:end]
                segment_ids = cluster_ids[start:end]
                segment_diag = PipelineDiagnostics(
                    coarse_cluster_count=diagnostics.coarse_cluster_count,
                    bayesian_cluster_count=int(np.unique(segment_ids).size),
                    merged_cluster_count=int(np.unique(segment_ids).size),
                    final_cluster_count=int(np.unique(segment_ids).size),
                )
                segment_scores.append(
                    internal_cluster_quality(
                        segment_features,
                        segment_toa,
                        segment_ids,
                        segment_diag,
                        candidate,
                    )
                )
            segment_mean = float(np.mean(segment_scores)) if segment_scores else combined_score
            segment_std = float(np.std(segment_scores)) if segment_scores else 0.0
            sample_score = 0.72 * combined_score + 0.28 * segment_mean - 0.32 * segment_std
            sample_scores.append(float(sample_score))
            sample_combined_scores.append(float(combined_score))
            sample_final_cluster_counts.append(int(diagnostics.final_cluster_count))

        complexity_penalty = candidate_complexity_penalty(candidate, config)
        consistency_mean = float(np.mean(sample_scores))
        consistency_median = float(np.median(sample_scores))
        consistency_min = float(np.min(sample_scores))
        consistency_std = float(np.std(sample_scores))
        score = (
            0.50 * consistency_median
            + 0.25 * consistency_min
            + 0.25 * consistency_mean
            - 0.30 * consistency_std
            - complexity_penalty
        )
        candidate_stats.append(
            {
                "config": candidate,
                "score": float(score),
                "combined_score": float(np.mean(sample_combined_scores)),
                "min_sample_score": consistency_min,
                "sample_score_std": consistency_std,
                "final_cluster_count": int(round(np.mean(sample_final_cluster_counts))),
            }
        )
        tiebreak = (candidate.coarse_cluster_count, candidate.graph_edge_threshold)
        if score > best_score + 1e-6 or (abs(score - best_score) <= 1e-6 and tiebreak < best_tiebreak):
            best_score = score
            best_tiebreak = tiebreak
            best_config = candidate

    base_stats = next(
        item
        for item in candidate_stats
        if item["config"].coarse_cluster_count == config.coarse_cluster_count
        and abs(item["config"].graph_edge_threshold - config.graph_edge_threshold) < 1e-9
        and abs(item["config"].global_merge_distance_factor - config.global_merge_distance_factor) < 1e-9
        and abs(item["config"].bayes_merge_weight - config.bayes_merge_weight) < 1e-9
    )
    underseparated_candidates = [
        item
        for item in candidate_stats
        if item["final_cluster_count"] >= base_stats["final_cluster_count"] + 6
    ]
    underseparated_override = False
    if underseparated_candidates:
        strongest_underseparated = max(
            underseparated_candidates,
            key=lambda item: (item["combined_score"], -item["config"].coarse_cluster_count),
        )
        combined_gain = strongest_underseparated["combined_score"] - base_stats["combined_score"]
        consistency_ok = strongest_underseparated["min_sample_score"] >= (base_stats["score"] - 0.10)
        if combined_gain >= 0.90 and consistency_ok:
            best_config = strongest_underseparated["config"]
            best_score = strongest_underseparated["score"]
            underseparated_override = True

    chosen_stats = next(
        item
        for item in candidate_stats
        if item["config"].coarse_cluster_count == best_config.coarse_cluster_count
        and abs(item["config"].graph_edge_threshold - best_config.graph_edge_threshold) < 1e-9
        and abs(item["config"].global_merge_distance_factor - best_config.global_merge_distance_factor) < 1e-9
        and abs(item["config"].bayes_merge_weight - best_config.bayes_merge_weight) < 1e-9
    )
    switched_to_more_complex = (
        best_config.coarse_cluster_count > config.coarse_cluster_count
        or best_config.graph_edge_threshold > config.graph_edge_threshold
        or best_config.global_merge_distance_factor < config.global_merge_distance_factor
        or best_config.bayes_merge_weight > config.bayes_merge_weight
    )
    score_gain = chosen_stats["score"] - base_stats["score"]
    allow_general_switch = (
        score_gain >= 1.60
        and chosen_stats["min_sample_score"] >= base_stats["score"]
    )
    if underseparated_override:
        return best_config, float(best_score), search_rows
    if switched_to_more_complex and base_stats["combined_score"] >= 12.0 and score_gain < 1.20:
        best_config = config
        best_score = base_stats["score"]
    elif best_config != config and not switched_to_more_complex and not allow_general_switch:
        best_config = config
        best_score = base_stats["score"]
    elif best_config != config and switched_to_more_complex and not allow_general_switch:
        best_config = config
        best_score = base_stats["score"]

    return best_config, float(best_score), search_rows


def run_pipeline_on_frame(
    df: pd.DataFrame,
    config: SortingConfig,
) -> tuple[np.ndarray, PipelineDiagnostics]:
    features = build_model_features(df, enhanced_toa=False)
    toa = df["TOA"].to_numpy(dtype=np.float64, copy=False)
    return run_pipeline_from_features(features, toa, config)


def moving_average(signal: np.ndarray, window: int) -> np.ndarray:
    if signal.size == 0 or window <= 1:
        return signal.astype(np.float32, copy=False)
    kernel = np.ones(window, dtype=np.float64) / window
    return np.convolve(signal.astype(np.float64, copy=False), kernel, mode="same").astype(np.float32, copy=False)


def build_coarse_partition_view(features: np.ndarray, config: SortingConfig) -> np.ndarray:
    log_gap = features[:, 0].astype(np.float32, copy=False)
    smooth_gap = moving_average(log_gap, 9)
    rhythm_deviation = np.abs(log_gap - smooth_gap).astype(np.float32, copy=False)

    base_block = np.column_stack(
        [
            log_gap,
            features[:, 1],
            features[:, 2],
            features[:, 3],
            features[:, 4],
        ]
    ).astype(np.float32, copy=False)
    standardized_base = robust_standardize(base_block)
    base_weights = np.array([0.80, 1.10, 1.10, 0.95, 0.95], dtype=np.float32)
    weighted_base = standardized_base * base_weights

    if config.coarse_rhythm_weight <= 0.0:
        return weighted_base

    rhythm_block = np.column_stack([smooth_gap, rhythm_deviation]).astype(np.float32, copy=False)
    standardized_rhythm = robust_standardize(rhythm_block)
    rhythm_weights = np.array(
        [
            config.coarse_rhythm_weight,
            config.coarse_rhythm_weight * 0.85,
        ],
        dtype=np.float32,
    )
    return np.column_stack([weighted_base, standardized_rhythm * rhythm_weights]).astype(np.float32, copy=False)


def coarse_partition(features: np.ndarray, config: SortingConfig) -> np.ndarray:
    standardized = build_coarse_partition_view(features, config)
    rng = np.random.default_rng(config.random_state)
    fit_size = min(features.shape[0], config.coarse_fit_sample_size)
    if fit_size < features.shape[0]:
        fit_idx = rng.choice(features.shape[0], size=fit_size, replace=False)
        fit_data = standardized[fit_idx]
    else:
        fit_data = standardized

    cluster_count = max(4, min(config.coarse_cluster_count, max(4, fit_size // 2500)))
    model = MiniBatchKMeans(
        n_clusters=cluster_count,
        batch_size=4096,
        random_state=config.random_state,
        n_init=3,
    )
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=UserWarning)
        model.fit(fit_data)

    coarse_ids = np.empty(features.shape[0], dtype=np.int32)
    for start in range(0, features.shape[0], config.predict_chunk_size):
        end = min(start + config.predict_chunk_size, features.shape[0])
        coarse_ids[start:end] = model.predict(standardized[start:end])
    return coarse_ids


def robust_standardize(block: np.ndarray) -> np.ndarray:
    median = np.median(block, axis=0)
    q25 = np.quantile(block, 0.25, axis=0)
    q75 = np.quantile(block, 0.75, axis=0)
    scale = np.where((q75 - q25) < 1e-6, 1.0, q75 - q25)
    return ((block - median) / scale).astype(np.float32, copy=False)


def choose_component_count(size: int, config: SortingConfig) -> int:
    if size < 1000:
        return 1
    estimate = int(np.sqrt(size / 600.0)) + 1
    return max(2, min(config.bgm_max_components, estimate))


def fit_bayesian_subclusters(
    features: np.ndarray,
    coarse_ids: np.ndarray,
    config: SortingConfig,
) -> np.ndarray:
    rng = np.random.default_rng(config.random_state)
    cluster_ids = np.full(features.shape[0], -1, dtype=np.int32)
    next_cluster_id = 0

    for coarse_id in np.unique(coarse_ids):
        mask = coarse_ids == coarse_id
        indices = np.flatnonzero(mask)
        block = features[indices]

        if block.shape[0] < 2:
            cluster_ids[indices] = next_cluster_id
            next_cluster_id += 1
            continue

        standardized = robust_standardize(block)
        n_components = choose_component_count(block.shape[0], config)

        if n_components == 1:
            cluster_ids[indices] = next_cluster_id
            next_cluster_id += 1
            continue

        if block.shape[0] > config.bgm_sample_size:
            sample_idx = rng.choice(block.shape[0], size=config.bgm_sample_size, replace=False)
            fit_data = standardized[sample_idx]
        else:
            fit_data = standardized

        model = BayesianGaussianMixture(
            n_components=n_components,
            covariance_type="diag",
            weight_concentration_prior_type="dirichlet_process",
            weight_concentration_prior=0.05,
            reg_covar=1e-4,
            max_iter=config.bgm_max_iter,
            random_state=config.random_state,
            init_params="random_from_data",
        )
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", category=ConvergenceWarning)
            model.fit(fit_data)

        local_pred = np.empty(block.shape[0], dtype=np.int32)
        for start in range(0, block.shape[0], config.predict_chunk_size):
            end = min(start + config.predict_chunk_size, block.shape[0])
            local_pred[start:end] = model.predict(standardized[start:end])

        local_counts = np.bincount(local_pred, minlength=n_components)
        min_component_size = max(25, int(block.shape[0] * config.min_component_ratio))
        stable_components = np.flatnonzero(local_counts >= min_component_size)
        if stable_components.size == 0:
            stable_components = np.array([int(np.argmax(local_counts))], dtype=np.int32)

        unstable_components = np.setdiff1d(np.unique(local_pred), stable_components, assume_unique=False)
        if unstable_components.size > 0:
            stable_lookup = {component: i for i, component in enumerate(stable_components)}
            unstable_mask = np.isin(local_pred, unstable_components)
            unstable_indices = np.flatnonzero(unstable_mask)
            for start in range(0, unstable_indices.size, config.predict_chunk_size):
                chunk_indices = unstable_indices[start : start + config.predict_chunk_size]
                probs = model.predict_proba(standardized[chunk_indices])[:, stable_components]
                local_pred[chunk_indices] = stable_components[np.argmax(probs, axis=1)]

        active_components = np.unique(local_pred)
        local_map = {component: next_cluster_id + i for i, component in enumerate(active_components)}
        cluster_ids[indices] = np.vectorize(local_map.get, otypes=[np.int32])(local_pred)
        next_cluster_id += len(active_components)

    return cluster_ids


def merge_global_clusters(
    features: np.ndarray,
    toa: np.ndarray,
    cluster_ids: np.ndarray,
    config: SortingConfig,
) -> tuple[np.ndarray, tuple]:
    """受约束图合并：逐边检查簇组相容性，阻止传递性单链合并。"""
    from constrained_merge import (
        MergePolicy,
        MergeDiagnostics,
        build_merge_problem,
        solve_constrained_merge,
    )

    merged = cluster_ids.astype(np.int32, copy=True)
    rounds: list[MergeDiagnostics] = []
    policy = MergePolicy(
        edge_threshold=config.graph_edge_threshold,
        min_group_compatibility=config.group_min_compatibility,
        max_dispersion_growth=config.max_dispersion_growth,
        max_conflict_fraction=config.max_conflict_fraction,
        bayes_weight=config.bayes_merge_weight,
    )
    for _ in range(config.graph_merge_rounds):
        _, inverse = np.unique(merged, return_inverse=True)
        current_count = int(np.unique(inverse).size)
        problem = build_merge_problem(
            features, toa, inverse,
            config.temporal_hist_bins,
            config.graph_neighbor_k,
            config.global_merge_distance_factor,
        )
        mapping, diagnostics = solve_constrained_merge(problem, policy)
        rounds.append(diagnostics)
        merged = mapping[inverse].astype(np.int32, copy=False)
        if diagnostics.accepted_merges <= 0:
            break
        if diagnostics.accepted_merges / max(current_count, 1) < config.graph_min_merge_fraction:
            break
    return merged, tuple(rounds)


def reassign_boundary_samples(
    features: np.ndarray,
    cluster_ids: np.ndarray,
    config: SortingConfig,
) -> np.ndarray:
    unique_ids, inverse = np.unique(cluster_ids, return_inverse=True)
    cluster_count = unique_ids.size
    if cluster_count <= 1:
        return cluster_ids

    counts = np.bincount(inverse).astype(np.int32)
    means = np.zeros((cluster_count, features.shape[1]), dtype=np.float32)
    variances = np.zeros((cluster_count, features.shape[1]), dtype=np.float32)
    priors = counts / counts.sum()

    for idx in range(cluster_count):
        block = features[inverse == idx]
        means[idx] = block.mean(axis=0)
        variances[idx] = np.maximum(block.var(axis=0), 1e-3)

    standardized_means = robust_standardize(means)
    pairwise = cdist(standardized_means, standardized_means, metric="euclidean")
    np.fill_diagonal(pairwise, np.inf)
    top_k = max(1, min(config.reassignment_top_k, cluster_count - 1))
    neighbor_order = np.argsort(pairwise, axis=1)[:, :top_k]

    refined = inverse.copy()
    log_priors = np.log(np.maximum(priors, 1e-12))

    for cluster_idx in range(cluster_count):
        if counts[cluster_idx] < config.reassignment_min_cluster_size:
            continue

        candidate_clusters = np.concatenate(([cluster_idx], neighbor_order[cluster_idx]))
        candidate_clusters = np.unique(candidate_clusters)
        sample_idx = np.flatnonzero(refined == cluster_idx)
        block = features[sample_idx]

        scores = []
        for candidate in candidate_clusters:
            diff = block - means[candidate]
            var = variances[candidate]
            log_likelihood = -0.5 * (
                np.sum(np.log(2.0 * np.pi * var)) + np.sum((diff * diff) / var, axis=1)
            )
            scores.append(log_likelihood + log_priors[candidate])
        score_matrix = np.column_stack(scores)

        best_pos = np.argmax(score_matrix, axis=1)
        best_score = score_matrix[np.arange(score_matrix.shape[0]), best_pos]

        current_pos = np.array(
            [np.where(candidate_clusters == cluster_idx)[0][0]] * score_matrix.shape[0],
            dtype=np.int32,
        )
        current_score = score_matrix[np.arange(score_matrix.shape[0]), current_pos]
        should_move = (best_score - current_score) > config.reassignment_margin

        if np.any(should_move):
            refined[sample_idx[should_move]] = candidate_clusters[best_pos[should_move]]

    _, final_ids = np.unique(refined, return_inverse=True)
    return final_ids.astype(np.int32, copy=False)


def clustering_accuracy(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    matrix = contingency_matrix(y_true, y_pred)
    row_ind, col_ind = linear_sum_assignment(matrix.max() - matrix)
    return float(matrix[row_ind, col_ind].sum() / matrix.sum())


def purity_score(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    matrix = contingency_matrix(y_true, y_pred)
    return float(np.sum(np.max(matrix, axis=0)) / matrix.sum())


def overclustering_ratio(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    true_clusters = np.unique(y_true).size
    pred_clusters = np.unique(y_pred).size
    return float(pred_clusters / true_clusters - 1.0)


def evaluate(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
    return {
        "sorting_rate": clustering_accuracy(y_true, y_pred),
        "purity": purity_score(y_true, y_pred),
        "overclustering_ratio": overclustering_ratio(y_true, y_pred),
        "nmi": float(normalized_mutual_info_score(y_true, y_pred)),
        "ari": float(adjusted_rand_score(y_true, y_pred)),
        "pred_cluster_count": int(np.unique(y_pred).size),
        "true_cluster_count": int(np.unique(y_true).size),
    }


def save_assignments(df: pd.DataFrame, cluster_ids: np.ndarray, output_csv: Path) -> None:
    ensure_dir(output_csv.parent)
    result = df.copy()
    result["cluster_id"] = cluster_ids.astype(np.int32, copy=False)
    result.to_csv(output_csv, index=False)


def process_dataset(csv_path: Path, config: SortingConfig, max_rows: int = 0) -> dict[str, float]:
    df = read_dataset(csv_path, max_rows=max_rows)
    dataset_name = csv_path.stem
    active_config, auto_search_score, search_rows = select_auto_config(df, config)
    cluster_ids, diagnostics = run_pipeline_on_frame(df, active_config)
    strategy = "auto_search" if config.auto_search_enabled else "universal"

    metrics = evaluate(df[LABEL_COLUMN].to_numpy(), cluster_ids)
    metrics["rows"] = int(len(df))
    metrics["dataset"] = dataset_name
    metrics["strategy"] = strategy
    metrics["auto_search_score"] = float(auto_search_score)
    metrics["auto_search_rows"] = int(search_rows)
    metrics["coarse_cluster_count"] = int(active_config.coarse_cluster_count)
    metrics["coarse_rhythm_weight"] = float(active_config.coarse_rhythm_weight)
    metrics["graph_edge_threshold"] = float(active_config.graph_edge_threshold)
    metrics["graph_merge_rounds"] = int(active_config.graph_merge_rounds)
    metrics["merge_distance_factor"] = float(active_config.global_merge_distance_factor)
    metrics["bayes_merge_weight"] = float(active_config.bayes_merge_weight)
    metrics["bayesian_cluster_count"] = int(diagnostics.bayesian_cluster_count)
    metrics["final_cluster_count"] = int(diagnostics.final_cluster_count)

    output_csv = config.output_dir / f"{csv_path.stem}_clustered.csv"
    save_assignments(df, cluster_ids, output_csv)
    return metrics


def main() -> None:
    args = parse_args()
    if not args.inputs:
        raise SystemExit(
            f"No input CSV files found. Put datasets under '{DATASET_DIR}' or pass them explicitly with --inputs."
        )
    output_dir = Path(args.output_dir).resolve()
    ensure_dir(output_dir)
    config = SortingConfig(
        output_dir=output_dir,
        bgm_sample_size=args.sample_size,
        bgm_max_components=args.max_components,
        graph_merge_rounds=args.graph_rounds,
        graph_min_merge_fraction=args.graph_min_merge_fraction,
        auto_search_enabled=not args.disable_auto_search,
    )
    config = universal_sorting_config(config)
    if args.graph_edge_threshold is not None:
        config = with_updates(config, graph_edge_threshold=args.graph_edge_threshold)

    all_metrics: list[dict[str, float]] = []
    for csv_file in [Path(path) for path in args.inputs]:
        metrics = process_dataset(csv_file, config, max_rows=args.max_rows)
        all_metrics.append(metrics)
        print(
            f"{metrics['dataset']}: rows={metrics['rows']} "
            f"sorting_rate={metrics['sorting_rate']:.4f} purity={metrics['purity']:.4f} "
            f"ocr={metrics['overclustering_ratio']:.4f} nmi={metrics['nmi']:.4f} ari={metrics['ari']:.4f} "
            f"coarse={metrics['coarse_cluster_count']} rhythm={metrics['coarse_rhythm_weight']:.2f} edge={metrics['graph_edge_threshold']:.2f} "
            f"merge={metrics['merge_distance_factor']:.2f} bayes={metrics['bayes_merge_weight']:.2f}"
        )

    summary = pd.DataFrame(all_metrics)
    summary_path = output_dir / "sorting_summary.csv"
    ensure_dir(summary_path.parent)
    summary.to_csv(summary_path, index=False)
    print(f"Saved summary to {summary_path}")


if __name__ == "__main__":
    main()
