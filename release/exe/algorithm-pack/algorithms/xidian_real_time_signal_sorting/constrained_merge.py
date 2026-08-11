"""受约束簇组逐边合并：阻止传递性单链合并，保持簇组整体相容性。

替换 bayesian_pulse_sorting.py 中的 UnionFind + merge_graph_once。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.spatial.distance import cdist


@dataclass(frozen=True)
class MergePolicy:
    edge_threshold: float
    min_group_compatibility: float
    max_dispersion_growth: float
    max_conflict_fraction: float
    bayes_weight: float


@dataclass(frozen=True)
class MergeProblem:
    initial_ids: np.ndarray
    counts: np.ndarray
    centroids: np.ndarray
    spreads: np.ndarray
    variances: np.ndarray
    temporal_stats: np.ndarray
    temporal_hists: np.ndarray
    pair_scores: np.ndarray
    pair_conflicts: np.ndarray
    candidate_edges: tuple[tuple[float, int, int], ...]


@dataclass(frozen=True)
class MergeDiagnostics:
    candidate_edges: int
    accepted_merges: int
    rejected_by_score: int
    rejected_by_compatibility: int
    rejected_by_dispersion: int
    rejected_by_conflict: int
    final_cluster_count: int


def _pooled_centroid(
    counts: np.ndarray, centroids: np.ndarray, members: list[int],
) -> np.ndarray:
    weights = counts[members].astype(np.float64)
    return np.average(centroids[members], axis=0, weights=weights)


def _pooled_dispersion(
    counts: np.ndarray, centroids: np.ndarray, variances: np.ndarray,
    members: list[int],
) -> float:
    weights = counts[members].astype(np.float64)
    center = np.average(centroids[members], axis=0, weights=weights)
    within = np.average(variances[members], axis=0, weights=weights)
    between_term = (centroids[members] - center) ** 2
    between = np.average(between_term, axis=0, weights=weights)
    return float(np.mean(within + between))


def _group_compatibility(
    problem: MergeProblem, left: list[int], right: list[int],
) -> tuple[float, float]:
    cross_scores = problem.pair_scores[np.ix_(left, right)]
    cross_conflicts = problem.pair_conflicts[np.ix_(left, right)]
    compatibility = float(np.quantile(cross_scores, 0.25))
    conflict_fraction = float(np.mean(cross_conflicts))
    return compatibility, conflict_fraction


def solve_constrained_merge(
    problem: MergeProblem, policy: MergePolicy,
) -> tuple[np.ndarray, MergeDiagnostics]:
    groups: dict[int, list[int]] = {
        i: [i] for i in range(len(problem.counts))
    }
    owner = np.arange(len(problem.counts), dtype=np.int32)
    rejected = {"score": 0, "compatibility": 0, "dispersion": 0, "conflict": 0}
    accepted = 0

    for edge_weight, left_base, right_base in problem.candidate_edges:
        left = int(owner[left_base])
        right = int(owner[right_base])
        if left == right:
            continue
        if edge_weight < policy.edge_threshold:
            rejected["score"] += 1
            continue
        left_members = groups[left]
        right_members = groups[right]
        compatibility, conflict_fraction = _group_compatibility(
            problem, left_members, right_members,
        )
        if compatibility < policy.min_group_compatibility:
            rejected["compatibility"] += 1
            continue
        if conflict_fraction > policy.max_conflict_fraction:
            rejected["conflict"] += 1
            continue
        left_dispersion = _pooled_dispersion(
            problem.counts, problem.centroids, problem.variances, left_members,
        )
        right_dispersion = _pooled_dispersion(
            problem.counts, problem.centroids, problem.variances, right_members,
        )
        merged_members = sorted(left_members + right_members)
        merged_dispersion = _pooled_dispersion(
            problem.counts, problem.centroids, problem.variances, merged_members,
        )
        baseline = max(left_dispersion, right_dispersion, 1e-9)
        if merged_dispersion / baseline > policy.max_dispersion_growth:
            rejected["dispersion"] += 1
            continue
        keep, drop = min(left, right), max(left, right)
        groups[keep] = merged_members
        del groups[drop]
        owner[merged_members] = keep
        accepted += 1

    roots = np.array([owner[i] for i in range(len(owner))], dtype=np.int32)
    _, mapping = np.unique(roots, return_inverse=True)
    diagnostics = MergeDiagnostics(
        candidate_edges=len(problem.candidate_edges),
        accepted_merges=accepted,
        rejected_by_score=rejected["score"],
        rejected_by_compatibility=rejected["compatibility"],
        rejected_by_dispersion=rejected["dispersion"],
        rejected_by_conflict=rejected["conflict"],
        final_cluster_count=int(np.unique(mapping).size),
    )
    return mapping.astype(np.int32), diagnostics


def _robust_standardize(features: np.ndarray) -> np.ndarray:
    median = np.median(features, axis=0)
    iqr = np.quantile(features, 0.75, axis=0) - np.quantile(features, 0.25, axis=0)
    scale = np.maximum(iqr, 1e-6)
    return (features - median) / scale


def build_merge_problem(
    features: np.ndarray,
    toa: np.ndarray,
    cluster_ids: np.ndarray,
    temporal_hist_bins: int,
    neighbor_k: int,
    distance_factor: float,
) -> MergeProblem:
    """Pre-compute all pair-wise statistics for constrained merging.

    Uses the same formulas as merge_graph_once: centroids, spreads,
    variances, temporal stats, temporal hists, and the five-component
    edge weight (distance, spread, size, time, bayes).
    """
    from bayesian_pulse_sorting import (
        build_cluster_temporal_features,
        gaussian_compatibility_score,
    )

    unique_ids, inverse = np.unique(cluster_ids, return_inverse=True)
    cluster_count = unique_ids.size

    counts = np.bincount(inverse).astype(np.int32)
    centroids = np.zeros((cluster_count, features.shape[1]), dtype=np.float32)
    spreads = np.zeros((cluster_count, features.shape[1]), dtype=np.float32)
    variances = np.zeros((cluster_count, features.shape[1]), dtype=np.float32)

    temporal_stats, temporal_hists = build_cluster_temporal_features(
        toa, inverse, cluster_count, temporal_hist_bins,
    )

    for idx in range(cluster_count):
        block = features[inverse == idx]
        centroids[idx] = np.median(block, axis=0)
        q25 = np.quantile(block, 0.25, axis=0)
        q75 = np.quantile(block, 0.75, axis=0)
        spreads[idx] = np.maximum(q75 - q25, 1e-3)
        variances[idx] = np.maximum(block.var(axis=0), 1e-3)

    # ── pair-wise scores (same formula as merge_graph_once) ──
    centroid_space = _robust_standardize(centroids)
    distances = cdist(centroid_space, centroid_space, metric="euclidean")
    np.fill_diagonal(distances, np.inf)

    nearest = np.min(distances, axis=1)
    finite_nearest = nearest[np.isfinite(nearest)]
    if finite_nearest.size == 0:
        merge_threshold = 1.0
    else:
        merge_threshold = max(0.75, float(np.median(finite_nearest) * distance_factor))

    pair_scores = np.zeros((cluster_count, cluster_count), dtype=np.float32)
    pair_conflicts = np.zeros((cluster_count, cluster_count), dtype=bool)

    for i in range(cluster_count):
        for j in range(i + 1, cluster_count):
            if not np.isfinite(distances[i, j]):
                continue

            small_pair = (
                counts[i] <= 1200 or counts[j] <= 1200  # global_merge_small_cluster_size
            )
            centroid_gap = np.abs(centroids[i] - centroids[j])
            spread_limit = 1.35 * np.maximum(spreads[i], spreads[j])
            compatible_dims = centroid_gap <= spread_limit
            compatible_ratio = float(np.mean(compatible_dims))

            if distances[i, j] > merge_threshold * 1.35:
                pair_conflicts[i, j] = pair_conflicts[j, i] = True
                continue

            # conflict detection
            if compatible_ratio < 0.8:
                pair_conflicts[i, j] = pair_conflicts[j, i] = True
            if not small_pair and compatible_ratio < 0.9:
                # need to check bayes_score
                pass  # bayes check below

            distance_score = 1.0 - min(distances[i, j] / (merge_threshold * 1.35), 1.0)
            spread_score = (
                float(np.mean(np.clip(spread_limit / np.maximum(centroid_gap, 1e-4), 0.0, 2.0)))
                / 2.0
            )
            size_score = 1.0 if small_pair else 0.7
            temporal_gap = np.abs(temporal_stats[i] - temporal_stats[j])
            temporal_score = 1.0 - min(
                float(np.mean(np.clip(temporal_gap[:4], 0.0, 3.0)) / 3.0), 1.0,
            )
            hist_den = max(
                float(np.linalg.norm(temporal_hists[i]) * np.linalg.norm(temporal_hists[j])),
                1e-6,
            )
            hist_similarity = float(
                np.dot(temporal_hists[i], temporal_hists[j]) / hist_den,
            )
            temporal_mix = 0.6 * temporal_score + 0.4 * hist_similarity
            bayes_score = gaussian_compatibility_score(
                centroids[i], variances[i], centroids[j], variances[j],
            )

            # mark conflicts for pairs with low bayes + low compatible_ratio
            if not small_pair and bayes_score < 0.28 and compatible_ratio < 0.9:
                pair_conflicts[i, j] = pair_conflicts[j, i] = True

            remaining_weight = 1.0 - 0.15  # default bayes_merge_weight
            edge_weight = (
                remaining_weight
                * (0.38 * distance_score + 0.27 * spread_score + 0.15 * size_score + 0.20 * temporal_mix)
                + 0.15 * bayes_score
            )
            pair_scores[i, j] = pair_scores[j, i] = float(edge_weight)

    # ── candidate edges: top-k nearest per cluster, deduped, sorted ──
    k = max(1, min(neighbor_k, cluster_count - 1))
    neighbor_order = np.argsort(distances, axis=1)[:, :k]
    seen: set[tuple[int, int]] = set()
    edges: list[tuple[float, int, int]] = []
    for i in range(cluster_count):
        for nbr in neighbor_order[i]:
            nbr = int(nbr)
            if i == nbr or not np.isfinite(pair_scores[i, nbr]):
                continue
            key = (min(i, nbr), max(i, nbr))
            if key in seen:
                continue
            seen.add(key)
            edges.append((float(pair_scores[i, nbr]), i, nbr))
    # sort by descending edge weight, then by node indices for determinism
    edges.sort(key=lambda x: (-x[0], x[1], x[2]))

    return MergeProblem(
        initial_ids=unique_ids,
        counts=counts,
        centroids=centroids,
        spreads=spreads,
        variances=variances,
        temporal_stats=temporal_stats,
        temporal_hists=temporal_hists,
        pair_scores=pair_scores,
        pair_conflicts=pair_conflicts.astype(np.float32),
        candidate_edges=tuple(edges),
    )
