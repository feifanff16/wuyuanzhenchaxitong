from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SEED_PATH = PROJECT_ROOT / "backend" / "app" / "data" / "radar_library_v1_seed.json"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def labels_csv(tmp_path: Path) -> Path:
    seed = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    path = tmp_path / "radar_model_labels.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "radar_id",
                "canonical_name",
                "display_name",
                "platform_type",
                "model_no",
                "enabled",
                "library_version",
            ],
        )
        writer.writeheader()
        for model in seed["models"]:
            writer.writerow(
                {
                    "radar_id": model["radar_id"],
                    "canonical_name": model["canonical_name"],
                    "display_name": model.get("display_name", model["canonical_name"]),
                    "platform_type": model["platform_type"],
                    "model_no": model["model_no"],
                    "enabled": 1,
                    "library_version": 1,
                }
            )
    return path


def test_chengdian2_metadata_maps_all_19_ids(labels_csv: Path):
    mapping = _load_module(
        "radar_library_labels_test",
        PROJECT_ROOT / "algorithms" / "shared" / "radar_library_labels.py",
    )
    metadata = np.load(
        PROJECT_ROOT / "algorithms" / "chengdian2_identify" / "best_model4_meta.npz"
    )
    label_ids = metadata["label_ids"].astype(int)

    assert label_ids.tolist() == list(range(1, 20))
    assert mapping.validate_label_ids(label_ids, 19, labels_csv) == list(range(1, 20))


def test_xidian_checkpoint_class_names_match_library(labels_csv: Path):
    import torch

    mapping = _load_module(
        "radar_library_labels_test_xidian",
        PROJECT_ROOT / "algorithms" / "shared" / "radar_library_labels.py",
    )
    checkpoint = torch.load(
        PROJECT_ROOT
        / "algorithms"
        / "xidian_cnn_transformer_identify"
        / "radar_cnn_transformer.pth",
        map_location="cpu",
        weights_only=False,
    )

    assert mapping.resolve_label_names(checkpoint["class_names"], labels_csv) == list(range(1, 20))


def test_zhongshan_class_index_maps_to_verified_radar_id(labels_csv: Path):
    mapping = _load_module(
        "radar_library_labels_test_zhongshan",
        PROJECT_ROOT / "algorithms" / "shared" / "radar_library_labels.py",
    )
    zhongshan = _load_module(
        "zhongshan_mapping_test",
        PROJECT_ROOT / "algorithms" / "zhongshan_identify" / "main.py",
    )

    radar_ids = mapping.validate_indexed_label_names(
        zhongshan.RADAR_LABEL_NAMES,
        19,
        labels_csv,
    )

    assert radar_ids[0] == 1
    assert radar_ids[18] == 19


def test_mapping_rejects_missing_duplicate_and_unknown_model_labels(labels_csv: Path):
    mapping = _load_module(
        "radar_library_labels_test_invalid",
        PROJECT_ROOT / "algorithms" / "shared" / "radar_library_labels.py",
    )

    with pytest.raises(ValueError, match="类别数"):
        mapping.validate_label_ids([1, 2], 19, labels_csv)
    with pytest.raises(ValueError, match="重复"):
        mapping.validate_label_ids([1] * 19, 19, labels_csv)
    with pytest.raises(ValueError, match="型号库"):
        mapping.resolve_label_names(["不存在的型号"], labels_csv)


def test_chengdian1_model_name_is_not_written_as_target_id(tmp_path: Path):
    chengdian1 = _load_module(
        "chengdian1_target_id_test",
        PROJECT_ROOT / "algorithms" / "chengdian1_identify" / "main.py",
    )
    native = chengdian1.pd.DataFrame(
        {
            "TOA": [0.0, 0.001],
            "CF": [9000.0, 9000.5],
            "PW": [2.0, 2.1],
            "DOA": [30.0, 30.1],
        }
    )
    output_file = tmp_path / "recognition_result.csv"

    chengdian1._write_recognition_output(
        native,
        np.asarray([1, 1]),
        tmp_path / "missing_labels.csv",
        output_file,
        known_models={1: "DZKD-地基1"},
    )

    row = chengdian1.pd.read_csv(output_file, keep_default_na=False).iloc[0]
    assert row["radar_type"] == "DZKD-地基1"
    assert row["matched_target_id"] == ""


def test_chengdian2_primary_output_preserves_one_row_per_sorting_cluster(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    chengdian2 = _load_module(
        "chengdian2_cluster_output_test",
        PROJECT_ROOT / "algorithms" / "chengdian2_identify" / "main.py",
    )
    input_file = tmp_path / "sorting_result.csv"
    chengdian2.pd.DataFrame(
        {
            "toa_s": [0.001, 0.002, 0.003],
            "doa_deg": [10.0, 11.0, 20.0],
            "rf_MHz": [1000.0, 1001.0, 2000.0],
            "pw_us": [1.0, 1.1, 2.0],
            "pa_dBm": [-40.0, -41.0, -50.0],
            "emitter_cluster_id": ["EC_001", "EC_002", "EC_003"],
        }
    ).to_csv(input_file, index=False, encoding="utf-8-sig")

    group_results = chengdian2.pd.DataFrame(
        [
            {"group_id": "EC_001", "pred_idx": 0, "radar_id": 1, "type": "DZKD-地基1", "confidence": 0.91, "n_rows": 10, "n_windows": 1},
            {"group_id": "EC_002", "pred_idx": 0, "radar_id": 1, "type": "DZKD-地基1", "confidence": 0.92, "n_rows": 20, "n_windows": 2},
            {"group_id": "EC_003", "pred_idx": 3, "radar_id": 4, "type": "DZKD-舰载1", "confidence": 0.93, "n_rows": 30, "n_windows": 3},
        ]
    )
    row_results = chengdian2.pd.DataFrame(
        {
            "TOA": [0.001, 0.002, 0.003],
            "DOA": [10.0, 11.0, 20.0],
            "CF": [1000.0, 1001.0, 2000.0],
            "PW": [1.0, 1.1, 2.0],
            "PA": [-40.0, -41.0, -50.0],
            "emitter_cluster_id": ["EC_001", "EC_002", "EC_003"],
            "pred_idx": [0, 0, 3],
            "radar_id": [1, 1, 4],
            "type": ["DZKD-地基1", "DZKD-地基1", "DZKD-舰载1"],
            "confidence": [0.91, 0.92, 0.93],
        }
    )
    monkeypatch.setattr(
        chengdian2,
        "_recognize_with_model",
        lambda _plugin_dir, _model_df, _params: (group_results, row_results, []),
    )
    monkeypatch.setattr(chengdian2, "_all_radar_names", lambda _plugin_dir: ["DZKD-地基1", "DZKD-舰载1"])
    monkeypatch.setattr(chengdian2, "_truth_types_from_source", lambda _source, _plugin_dir: set())

    output_dir = tmp_path / "output"
    result = chengdian2.run({"input_file": str(input_file), "output_dir": str(output_dir), "params": {}})

    rows = chengdian2.pd.read_csv(result["output_file"], keep_default_na=False)
    assert rows["emitter_cluster_id"].tolist() == ["EC_001", "EC_002", "EC_003"]
    assert rows["predicted_radar_id"].tolist() == [1, 1, 4]
    assert rows["radar_type"].tolist() == ["DZKD-地基1", "DZKD-地基1", "DZKD-舰载1"]
    assert result["emitters_recognized"] == 2
