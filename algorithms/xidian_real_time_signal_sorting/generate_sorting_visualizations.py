from __future__ import annotations

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import hsv_to_rgb
from sklearn.decomposition import PCA
from sklearn.manifold import TSNE

from bayesian_pulse_sorting import build_model_features


ROOT = Path(__file__).resolve().parent
DATASET_DIR = ROOT / "dataset"
SORTING_DIR = ROOT / "paper_top10_chapter4_full"
OUTPUT_DIR = ROOT / "sorting_visualizations"
MAPPING_PATH = ROOT / "paper_top10_scene_mapping.json"

RANDOM_STATE = 42
MAX_POINTS = 9000
TOP_SCENE_COUNT = 4


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def load_scene_mapping() -> dict[str, str]:
    rows = json.loads(MAPPING_PATH.read_text(encoding="utf-8"))
    mapping: dict[str, str] = {}
    for row in rows:
        mapping[row["source_stem"]] = f"场景{row['scene_id']}"
    return mapping


def discrete_colors(label_count: int) -> np.ndarray:
    if label_count <= 0:
        return np.zeros((0, 3), dtype=np.float32)
    hues = np.linspace(0.0, 1.0, label_count, endpoint=False, dtype=np.float32)
    saturation = np.full(label_count, 0.68, dtype=np.float32)
    value = np.full(label_count, 0.90, dtype=np.float32)
    return hsv_to_rgb(np.column_stack([hues, saturation, value]))


def sample_indices(frame: pd.DataFrame, max_points: int, seed: int) -> np.ndarray:
    if len(frame) <= max_points:
        return np.arange(len(frame), dtype=np.int64)
    rng = np.random.default_rng(seed)
    return np.sort(rng.choice(len(frame), size=max_points, replace=False))


def build_embedding(frame: pd.DataFrame, seed: int) -> np.ndarray:
    features = build_model_features(frame, enhanced_toa=False).astype(np.float64, copy=False)
    pca_dim = min(5, features.shape[1], len(frame))
    reduced = PCA(n_components=pca_dim, random_state=seed).fit_transform(features)
    perplexity = float(np.clip(len(frame) / 80.0, 20.0, 45.0))
    embedding = TSNE(
        n_components=2,
        init="pca",
        learning_rate="auto",
        perplexity=perplexity,
        max_iter=1000,
        random_state=seed,
        verbose=0,
    ).fit_transform(reduced)
    return embedding.astype(np.float32, copy=False)


def scatter_by_labels(
    ax: plt.Axes,
    embedding: np.ndarray,
    labels: np.ndarray,
    *,
    title: str,
    subtitle: str,
    noise_mask: np.ndarray | None = None,
) -> None:
    unique_labels = np.unique(labels)
    colors = discrete_colors(len(unique_labels))
    label_to_color = {label: colors[idx] for idx, label in enumerate(unique_labels)}

    point_colors = np.zeros((len(labels), 3), dtype=np.float32)
    for idx, label in enumerate(labels):
        point_colors[idx] = label_to_color[label]

    if noise_mask is not None and noise_mask.any():
        point_colors[noise_mask] = np.array([0.72, 0.72, 0.72], dtype=np.float32)

    ax.scatter(
        embedding[:, 0],
        embedding[:, 1],
        c=point_colors,
        s=5,
        alpha=0.82,
        linewidths=0.0,
        rasterized=True,
    )
    ax.set_title(title, fontsize=14, fontweight="bold")
    ax.text(
        0.01,
        0.99,
        subtitle,
        transform=ax.transAxes,
        ha="left",
        va="top",
        fontsize=10,
        bbox=dict(boxstyle="round,pad=0.25", facecolor="white", edgecolor="#999999", alpha=0.85),
    )
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_xlabel("")
    ax.set_ylabel("")
    for spine in ax.spines.values():
        spine.set_visible(False)


def save_scene_visuals(
    paper_name: str,
    raw_df: pd.DataFrame,
    sorted_df: pd.DataFrame,
    summary_row: pd.Series,
    output_dir: Path,
    seed: int,
) -> dict[str, str]:
    sample_idx = sample_indices(raw_df, MAX_POINTS, seed)
    sampled_raw = raw_df.iloc[sample_idx].reset_index(drop=True)
    sampled_sorted = sorted_df.iloc[sample_idx].reset_index(drop=True)

    embedding = build_embedding(sampled_raw, seed)

    true_labels = sampled_raw["emitter_id"].to_numpy()
    pred_labels = sampled_sorted["cluster_id"].to_numpy()
    noise_mask = sampled_raw["is_noise"].to_numpy(dtype=np.int32) > 0 if "is_noise" in sampled_raw.columns else None

    emitter_count = int(pd.unique(raw_df["emitter_id"]).size)
    cluster_count = int(pd.unique(sorted_df["cluster_id"]).size)

    before_subtitle = f"清洗后数据 | 抽样点数={len(sampled_raw)} | 真实辐射源数={emitter_count}"
    after_subtitle = (
        f"分选后结果 | 分选率={summary_row['sorting_rate']:.4f} | "
        f"Purity={summary_row['purity']:.4f} | 聚类数={cluster_count}"
    )

    before_path = output_dir / f"{paper_name}_before.png"
    after_path = output_dir / f"{paper_name}_after.png"
    compare_path = output_dir / f"{paper_name}_compare.png"

    fig_before, ax_before = plt.subplots(figsize=(8.4, 6.8), dpi=220)
    scatter_by_labels(
        ax_before,
        embedding,
        true_labels,
        title=f"{paper_name}：清洗后未分选",
        subtitle=before_subtitle,
        noise_mask=noise_mask,
    )
    fig_before.tight_layout()
    fig_before.savefig(before_path, bbox_inches="tight")
    plt.close(fig_before)

    fig_after, ax_after = plt.subplots(figsize=(8.4, 6.8), dpi=220)
    scatter_by_labels(
        ax_after,
        embedding,
        pred_labels,
        title=f"{paper_name}：分选后",
        subtitle=after_subtitle,
    )
    fig_after.tight_layout()
    fig_after.savefig(after_path, bbox_inches="tight")
    plt.close(fig_after)

    fig_compare, axes = plt.subplots(1, 2, figsize=(15.5, 6.8), dpi=220)
    scatter_by_labels(
        axes[0],
        embedding,
        true_labels,
        title=f"{paper_name}：清洗后未分选",
        subtitle=before_subtitle,
        noise_mask=noise_mask,
    )
    scatter_by_labels(
        axes[1],
        embedding,
        pred_labels,
        title=f"{paper_name}：分选后",
        subtitle=after_subtitle,
    )
    fig_compare.suptitle(
        f"{paper_name} 脉冲可视化对比（同一嵌入空间）",
        fontsize=16,
        fontweight="bold",
        y=1.02,
    )
    fig_compare.tight_layout()
    fig_compare.savefig(compare_path, bbox_inches="tight")
    plt.close(fig_compare)

    return {
        "paper_name": paper_name,
        "before": str(before_path),
        "after": str(after_path),
        "compare": str(compare_path),
    }


def save_overview(
    chosen_rows: list[pd.Series],
    mapping: dict[str, str],
    output_dir: Path,
) -> Path:
    rows = len(chosen_rows)
    fig, axes = plt.subplots(rows, 2, figsize=(15.5, 5.6 * rows), dpi=220)
    if rows == 1:
        axes = np.array([axes])

    for row_idx, summary_row in enumerate(chosen_rows):
        stem = str(summary_row["dataset"]).replace("_cleaned", "")
        paper_name = mapping.get(stem, stem)

        raw_path = DATASET_DIR / f"{stem}_cleaned.csv"
        sorted_path = SORTING_DIR / f"{stem}_cleaned_clustered.csv"
        raw_df = pd.read_csv(raw_path)
        sorted_df = pd.read_csv(sorted_path)

        sample_idx = sample_indices(raw_df, MAX_POINTS, RANDOM_STATE + row_idx)
        sampled_raw = raw_df.iloc[sample_idx].reset_index(drop=True)
        sampled_sorted = sorted_df.iloc[sample_idx].reset_index(drop=True)
        embedding = build_embedding(sampled_raw, RANDOM_STATE + row_idx)

        true_labels = sampled_raw["emitter_id"].to_numpy()
        pred_labels = sampled_sorted["cluster_id"].to_numpy()
        noise_mask = sampled_raw["is_noise"].to_numpy(dtype=np.int32) > 0 if "is_noise" in sampled_raw.columns else None

        scatter_by_labels(
            axes[row_idx, 0],
            embedding,
            true_labels,
            title=f"{paper_name}：清洗后未分选",
            subtitle=f"真实辐射源数={pd.unique(raw_df['emitter_id']).size}",
            noise_mask=noise_mask,
        )
        scatter_by_labels(
            axes[row_idx, 1],
            embedding,
            pred_labels,
            title=f"{paper_name}：分选后",
            subtitle=f"分选率={summary_row['sorting_rate']:.4f} | Purity={summary_row['purity']:.4f}",
        )

    fig.suptitle("代表性场景的脉冲分选前后可视化总览", fontsize=18, fontweight="bold", y=0.995)
    fig.tight_layout()
    output_path = output_dir / "sorting_visualization_overview.png"
    fig.savefig(output_path, bbox_inches="tight")
    plt.close(fig)
    return output_path


def main() -> None:
    ensure_dir(OUTPUT_DIR)

    mapping = load_scene_mapping()
    summary = pd.read_csv(SORTING_DIR / "sorting_summary.csv")
    chosen_rows = list(summary.sort_values("sorting_rate", ascending=False).head(TOP_SCENE_COUNT).to_dict("records"))

    manifest_rows: list[dict[str, str | float]] = []
    for offset, summary_row_dict in enumerate(chosen_rows):
        summary_row = pd.Series(summary_row_dict)
        stem = str(summary_row["dataset"]).replace("_cleaned", "")
        paper_name = mapping.get(stem, stem)
        raw_path = DATASET_DIR / f"{stem}_cleaned.csv"
        sorted_path = SORTING_DIR / f"{stem}_cleaned_clustered.csv"

        raw_df = pd.read_csv(raw_path)
        sorted_df = pd.read_csv(sorted_path)
        paths = save_scene_visuals(
            paper_name,
            raw_df,
            sorted_df,
            summary_row,
            OUTPUT_DIR,
            RANDOM_STATE + offset,
        )
        manifest_rows.append(
            {
                "paper_name": paper_name,
                "dataset": summary_row["dataset"],
                "sorting_rate": float(summary_row["sorting_rate"]),
                "purity": float(summary_row["purity"]),
                "before_path": paths["before"],
                "after_path": paths["after"],
                "compare_path": paths["compare"],
            }
        )

    overview_path = save_overview([pd.Series(row) for row in chosen_rows], mapping, OUTPUT_DIR)
    manifest = pd.DataFrame(manifest_rows)
    manifest["overview_path"] = str(overview_path)
    manifest.to_csv(OUTPUT_DIR / "visualization_manifest.csv", index=False, encoding="utf-8-sig")
    print(OUTPUT_DIR)


if __name__ == "__main__":
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Arial Unicode MS", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    main()
