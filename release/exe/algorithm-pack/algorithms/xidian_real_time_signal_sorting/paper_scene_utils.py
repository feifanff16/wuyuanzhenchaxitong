from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
DATASET_DIR = ROOT / "dataset"
SCENE_MAPPING_PATH = ROOT / "paper_top10_scene_mapping.json"


def load_scene_mapping() -> list[dict[str, object]]:
    with SCENE_MAPPING_PATH.open("r", encoding="utf-8") as fh:
        rows = json.load(fh)
    return list(rows)


SCENE_MAPPING = load_scene_mapping()
SCENE_BY_STEM = {str(row["source_stem"]): row for row in SCENE_MAPPING}
SCENE_BY_CSV = {str(row["source_csv"]): row for row in SCENE_MAPPING}


def scene_csv_paths() -> list[Path]:
    return [DATASET_DIR / str(row["source_csv"]) for row in SCENE_MAPPING]


def paper_name_from_dataset(dataset_name: str) -> str:
    stem = dataset_name.replace("_cleaned", "").replace(".csv", "")
    row = SCENE_BY_STEM.get(stem)
    return str(row["paper_name"]) if row else dataset_name


def scene_id_from_dataset(dataset_name: str) -> int | None:
    stem = dataset_name.replace("_cleaned", "").replace(".csv", "")
    row = SCENE_BY_STEM.get(stem)
    return int(row["scene_id"]) if row else None


def source_stems() -> list[str]:
    return [str(row["source_stem"]) for row in SCENE_MAPPING]
