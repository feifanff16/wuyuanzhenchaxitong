"""受约束合并核心测试：防连锁合并、允许正常合并、确定性。"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
ALGO_DIR = ROOT / "algorithms" / "xidian_real_time_signal_sorting"
sys.path.insert(0, str(ALGO_DIR))

from constrained_merge import (  # noqa: E402
    MergePolicy,
    build_merge_problem,
    solve_constrained_merge,
)


def _block(
    center: tuple[float, float], start: float, seed: int,
) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    features = rng.normal(center, (0.05, 0.05), size=(120, 2)).astype(np.float32)
    toa = start + np.arange(120, dtype=np.float64) * 0.001
    return features, toa


def test_bridge_edge_cannot_chain_merge_incompatible_end_groups():
    """A-B 相似、B-C 相似但 A-C 不相容时不得连锁合并。"""
    a, ta = _block((0.00, 0.00), 0.0, 1)
    b, tb = _block((0.04, 0.02), 0.0, 2)
    c, tc = _block((0.35, 0.40), 1.0, 3)
    features = np.vstack([a, b, c])
    toa = np.concatenate([ta, tb, tc])
    initial = np.repeat(np.arange(3, dtype=np.int32), 120)
    problem = build_merge_problem(features, toa, initial, 10, 2, 2.0)
    mapping, diagnostics = solve_constrained_merge(
        problem,
        MergePolicy(
            edge_threshold=0.20,
            min_group_compatibility=0.45,
            max_dispersion_growth=1.35,
            max_conflict_fraction=0.0,
            bayes_weight=0.15,
        ),
    )
    # B merges with A (closer), C stays separate — chain merge prevented
    assert len(np.unique(mapping)) == 2
    assert mapping[0] == mapping[1]  # A and B merged
    assert mapping[2] != mapping[1]  # C not merged with AB
    # At least one rejection reason (score / conflict / dispersion) blocked the chain
    total_rejected = (
        diagnostics.rejected_by_score
        + diagnostics.rejected_by_compatibility
        + diagnostics.rejected_by_conflict
        + diagnostics.rejected_by_dispersion
    )
    assert total_rejected > 0


def test_two_compatible_groups_merge():
    """两个整体相容的簇组可以正常合并。"""
    a, ta = _block((0.00, 0.00), 0.0, 4)
    b, tb = _block((0.04, 0.03), 0.0, 5)
    features = np.vstack([a, b])
    toa = np.concatenate([ta, tb])
    initial = np.repeat(np.arange(2, dtype=np.int32), 120)
    problem = build_merge_problem(features, toa, initial, 10, 1, 2.0)
    mapping, diagnostics = solve_constrained_merge(
        problem,
        MergePolicy(0.20, 0.35, 1.80, 0.25, 0.15),
    )
    assert mapping.tolist() == [0, 0]
    assert diagnostics.accepted_merges == 1


def test_same_problem_and_policy_are_deterministic():
    """相同数据、参数产生一致结果。"""
    a, ta = _block((0.00, 0.00), 0.0, 6)
    b, tb = _block((0.04, 0.03), 0.0, 7)
    features = np.vstack([a, b])
    toa = np.concatenate([ta, tb])
    initial = np.repeat(np.arange(2, dtype=np.int32), 120)
    problem = build_merge_problem(features, toa, initial, 10, 1, 2.0)
    policy = MergePolicy(0.20, 0.35, 1.80, 0.25, 0.15)
    first, first_diag = solve_constrained_merge(problem, policy)
    second, second_diag = solve_constrained_merge(problem, policy)
    assert np.array_equal(first, second)
    assert first_diag == second_diag
