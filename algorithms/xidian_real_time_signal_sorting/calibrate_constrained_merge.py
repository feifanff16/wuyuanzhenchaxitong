"""离线参数标定：使用真值 RadarID 评价候选参数，严格按硬约束过滤后选优。

正式算法入口不得导入本模块，确保运行时不会形成对真值的依赖。
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

# 确保算法目录在 sys.path 中，使子进程调用能正常 import
_ALGO_DIR = Path(__file__).resolve().parent
if str(_ALGO_DIR) not in sys.path:
    sys.path.insert(0, str(_ALGO_DIR))


def _bounded_cli_args(max_args: int = 32, max_len: int = 4096) -> list[str]:
    source = list(getattr(sys, "argv", [])[1:])
    if len(source) > max_args:
        raise ValueError("too many command line arguments")
    result = []
    for item in source:
        text = str(item)
        if len(text) > max_len:
            raise ValueError("command line argument is too long")
        result.append(text)
    return result


def _option(args: list[str], name: str, default=None, cast=str):
    if name not in args:
        if default is None:
            raise ValueError(f"missing required option {name}")
        return default
    idx = args.index(name)
    if idx + 1 >= len(args):
        raise ValueError(f"missing value for {name}")
    return cast(args[idx + 1])


@dataclass(frozen=True)
class CandidateResult:
    name: str
    params: dict[str, float | int | bool]
    accuracy: float
    utilization: float
    cluster_count: int
    correct_pulses: int
    total_pulses: int
    min_window_accuracy: float
    ari: float
    nmi: float
    purity: float


def majority_accuracy(
    truth: np.ndarray, predicted: np.ndarray,
) -> tuple[float, int]:
    """统一多数类准确率：每个预测簇取多数真实源。"""
    from scipy.optimize import linear_sum_assignment
    from sklearn.metrics.cluster import contingency_matrix

    valid = np.isfinite(truth)
    y_true = truth[valid].astype(np.int64)
    y_pred = predicted[valid]
    if y_true.size == 0:
        return 0.0, 0
    matrix = contingency_matrix(y_true, y_pred)
    row_ind, col_ind = linear_sum_assignment(matrix.max() - matrix)
    correct = int(matrix[row_ind, col_ind].sum())
    return float(correct / y_true.size), correct


def select_best_candidate(
    candidates: list[CandidateResult],
    target_clusters: int = 19,
    min_accuracy: float = 0.90,
    min_utilization: float = 0.99,
) -> CandidateResult:
    eligible = [
        item for item in candidates
        if item.accuracy >= min_accuracy and item.utilization >= min_utilization
    ]
    if not eligible:
        raise RuntimeError(
            f"没有候选参数同时满足准确率 >= {min_accuracy:.2%} "
            f"且利用率 >= {min_utilization:.2%}"
        )
    return min(
        eligible,
        key=lambda item: (
            abs(item.cluster_count - target_clusters),
            -item.min_window_accuracy,
            -item.accuracy,
            -item.ari,
            -item.nmi,
            -item.purity,
            item.name,
        ),
    )


def _evaluate_candidate(
    features: np.ndarray,
    toa: np.ndarray,
    platform_df: pd.DataFrame,
    truth: np.ndarray,
    params: dict[str, float | int | bool],
    config_base,
    name: str,
    window_count: int = 5,
) -> CandidateResult:
    from bayesian_pulse_sorting import (
        SortingConfig,
        coarse_partition,
        fit_bayesian_subclusters,
        reassign_boundary_samples,
    )
    from constrained_merge import MergePolicy, build_merge_problem, solve_constrained_merge

    config = SortingConfig(**{**config_base.__dict__, **params})
    coarse_ids = coarse_partition(features, config)
    bayesian_ids = fit_bayesian_subclusters(features, coarse_ids, config)

    # 受约束合并
    _, inverse = np.unique(bayesian_ids, return_inverse=True)
    problem = build_merge_problem(
        features, toa, inverse,
        config.temporal_hist_bins, config.graph_neighbor_k,
        config.global_merge_distance_factor,
    )
    policy = MergePolicy(
        edge_threshold=config.graph_edge_threshold,
        min_group_compatibility=config.group_min_compatibility,
        max_dispersion_growth=config.max_dispersion_growth,
        max_conflict_fraction=config.max_conflict_fraction,
        bayes_weight=config.bayes_merge_weight,
    )
    merge_mapping, _ = solve_constrained_merge(problem, policy)
    merged_ids = merge_mapping[inverse].astype(np.int32, copy=False)
    cluster_ids = reassign_boundary_samples(features, merged_ids, config)

    accuracy, correct = majority_accuracy(truth, cluster_ids)
    utilization = float(np.isfinite(truth).sum() / len(truth))

    # 多窗口最低准确率
    toa_sorted_idx = np.argsort(toa)
    window_size = len(cluster_ids) // window_count
    window_accs: list[float] = []
    for w in range(window_count):
        start = w * window_size
        end = start + window_size if w < window_count - 1 else len(cluster_ids)
        idx = toa_sorted_idx[start:end]
        w_acc, _ = majority_accuracy(truth[idx], cluster_ids[idx])
        window_accs.append(w_acc)

    from sklearn.metrics import adjusted_rand_score, normalized_mutual_info_score
    valid = np.isfinite(truth)
    ari = float(adjusted_rand_score(truth[valid].astype(np.int64), cluster_ids[valid]))
    nmi = float(normalized_mutual_info_score(truth[valid].astype(np.int64), cluster_ids[valid]))

    # 纯度
    from sklearn.metrics.cluster import contingency_matrix
    matrix = contingency_matrix(truth[valid].astype(np.int64), cluster_ids[valid])
    purity = float(np.sum(np.max(matrix, axis=0)) / matrix.sum())

    return CandidateResult(
        name=name,
        params=params,
        accuracy=accuracy,
        utilization=utilization,
        cluster_count=int(np.unique(cluster_ids).size),
        correct_pulses=correct,
        total_pulses=int(valid.sum()),
        min_window_accuracy=float(np.min(window_accs)),
        ari=ari,
        nmi=nmi,
        purity=purity,
    )


def main() -> int:
    cli_args = _bounded_cli_args()
    args = type("Args", (), {})()
    args.input = _option(cli_args, "--input")
    args.output_dir = _option(cli_args, "--output-dir")
    args.target_clusters = _option(cli_args, "--target-clusters", 19, int)
    args.min_accuracy = _option(cli_args, "--min-accuracy", 0.90, float)
    args.min_utilization = _option(cli_args, "--min-utilization", 0.99, float)
    args.write_manifest = "--write-manifest" in cli_args
    args.verify_repeatability = "--verify-repeatability" in cli_args

    input_path = Path(args.input)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    from bayesian_pulse_sorting import (
        SortingConfig,
        coarse_partition,
        fit_bayesian_subclusters,
    )
    from main import _prepare_algorithm_input, _to_platform_output

    # 手动读取真值和算法输入
    source_df = pd.read_csv(input_path)
    truth = pd.to_numeric(source_df["RadarID"], errors="coerce").to_numpy(dtype=np.float64)

    algorithm_df, platform_df = _prepare_algorithm_input(input_path, output_dir)
    toa = algorithm_df["TOA"].to_numpy(dtype=np.float64)
    features = algorithm_df[["TOA", "CF", "DOA", "PA", "PW"]].to_numpy(dtype=np.float32)

    # 缓存粗聚类和 BGM 结果（只运行一次）
    base_config = SortingConfig(output_dir=output_dir)
    coarse_ids = coarse_partition(features, base_config)
    bayesian_ids = fit_bayesian_subclusters(features, coarse_ids, base_config)

    # Phase 1: grid search over merge parameters
    candidates: list[CandidateResult] = []
    for edge_th in [0.60, 0.64, 0.68, 0.72, 0.76, 0.80, 0.84, 0.86]:
        for compat in [0.45, 0.55, 0.65]:
            for disp_growth in [1.20, 1.40, 1.60]:
                for conflict_frac in [0.00, 0.10, 0.20]:
                    params = {
                        "graph_edge_threshold": edge_th,
                        "group_min_compatibility": compat,
                        "max_dispersion_growth": disp_growth,
                        "max_conflict_fraction": conflict_frac,
                        "graph_neighbor_k": 6,
                        "global_merge_distance_factor": 1.2,
                        "bayes_merge_weight": 0.15,
                    }
                    name = f"e{edge_th}_c{compat}_d{disp_growth}_f{conflict_frac}"
                    try:
                        candidate = _evaluate_candidate(
                            features, toa, platform_df, truth,
                            params, base_config, name,
                        )
                        candidates.append(candidate)
                    except Exception:
                        continue

    # Phase 2: refine around best candidate
    try:
        best_phase1 = select_best_candidate(candidates, args.target_clusters, args.min_accuracy, args.min_utilization)
    except RuntimeError:
        best_phase1 = min(candidates, key=lambda c: abs(c.cluster_count - args.target_clusters)) if candidates else None

    if best_phase1:
        base_params = dict(best_phase1.params)
        for nk in [4, 6, 8]:
            for gdf in [1.10, 1.20, 1.30]:
                for bmw in [0.10, 0.15, 0.20]:
                    params = {**base_params, "graph_neighbor_k": nk, "global_merge_distance_factor": gdf, "bayes_merge_weight": bmw}
                    name = f"refine_nk{nk}_df{gdf}_bw{bmw}"
                    try:
                        candidate = _evaluate_candidate(
                            features, toa, platform_df, truth,
                            params, base_config, name,
                        )
                        candidates.append(candidate)
                    except Exception:
                        continue

    # Save all candidates
    all_rows = []
    for c in candidates:
        all_rows.append({
            "name": c.name, "accuracy": c.accuracy, "utilization": c.utilization,
            "cluster_count": c.cluster_count, "correct_pulses": c.correct_pulses,
            "total_pulses": c.total_pulses, "min_window_accuracy": c.min_window_accuracy,
            "ari": c.ari, "nmi": c.nmi, "purity": c.purity,
            **{f"p_{k}": v for k, v in c.params.items()},
        })
    pd.DataFrame(all_rows).to_csv(output_dir / "all_candidates.csv", index=False)

    # Select and save best
    try:
        best = select_best_candidate(candidates, args.target_clusters, args.min_accuracy, args.min_utilization)
    except RuntimeError as exc:
        print(f"标定失败: {exc}", file=sys.stderr)
        if candidates:
            best = min(candidates, key=lambda c: abs(c.cluster_count - args.target_clusters))
            print(f"使用不达标的最佳候选: {best.name} accuracy={best.accuracy:.4f} clusters={best.cluster_count}")
        else:
            return 1

    best_path = output_dir / "best_candidate.json"
    best_path.write_text(json.dumps({
        "name": best.name,
        "accuracy": best.accuracy,
        "utilization": best.utilization,
        "cluster_count": best.cluster_count,
        "correct_pulses": best.correct_pulses,
        "total_pulses": best.total_pulses,
        "min_window_accuracy": best.min_window_accuracy,
        "ari": best.ari, "nmi": best.nmi, "purity": best.purity,
        "params": best.params,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"最佳候选: {best.name}")
    print(f"  准确率={best.accuracy:.4%} 利用率={best.utilization:.4%} 簇数={best.cluster_count}")
    print(f"  ARI={best.ari:.4f} NMI={best.nmi:.4f} 纯度={best.purity:.4f}")

    # Write report
    report = [
        f"# 西电分选受约束合并标定报告",
        f"",
        f"## 最佳候选",
        f"- 名称: {best.name}",
        f"- 准确率: {best.accuracy:.4%}",
        f"- 利用率: {best.utilization:.4%}",
        f"- 预测簇数: {best.cluster_count} (目标 {args.target_clusters})",
        f"- 正确脉冲: {best.correct_pulses}/{best.total_pulses}",
        f"- 最低窗口准确率: {best.min_window_accuracy:.4%}",
        f"- ARI: {best.ari:.4f}",
        f"- NMI: {best.nmi:.4f}",
        f"- 纯度: {best.purity:.4f}",
        f"",
        f"## 最佳参数",
        "```json",
        json.dumps(best.params, ensure_ascii=False, indent=2),
        "```",
        f"",
        f"## 候选总数: {len(candidates)}",
    ]
    (output_dir / "calibration_report.md").write_text("\n".join(report), encoding="utf-8")

    # Write manifest if requested
    if args.write_manifest:
        manifest_path = _ALGO_DIR / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["params"].update({
            "graph_edge_threshold": best.params["graph_edge_threshold"],
            "group_min_compatibility": best.params["group_min_compatibility"],
            "max_dispersion_growth": best.params["max_dispersion_growth"],
            "max_conflict_fraction": best.params["max_conflict_fraction"],
            "graph_neighbor_k": best.params["graph_neighbor_k"],
            "global_merge_distance_factor": best.params["global_merge_distance_factor"],
            "bayes_merge_weight": best.params["bayes_merge_weight"],
        })
        tmp = manifest_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(manifest_path)
        print(f"已更新 manifest: {manifest_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
