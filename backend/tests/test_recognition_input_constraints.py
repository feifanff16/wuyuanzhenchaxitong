from __future__ import annotations

import csv
import importlib.util
import sys
import types
from pathlib import Path

import numpy as np
import pandas as pd
import pytest


ROOT = Path(__file__).resolve().parents[2]


def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, object]]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_chengdian1_requires_sorted_cluster_input(tmp_path: Path):
    module = _load_module(ROOT / "algorithms" / "chengdian1_identify" / "main.py", "chengdian1_identify_main")

    csv_path = _write_csv(
        tmp_path / "input.csv",
        ["TOA", "DOA", "CF", "PW", "PA"],
        [{"TOA": 1, "DOA": 2, "CF": 3, "PW": 4, "PA": 5}],
    )

    with pytest.raises(ValueError, match="sorting result"):
        module._prepare_algorithm_input(csv_path, tmp_path)


def test_chengdian1_existing_cluster_recognition_uses_original_rf_scale_and_dense_labels(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    module = _load_module(ROOT / "algorithms" / "chengdian1_identify" / "main.py", "chengdian1_identify_main")
    captured: dict[str, object] = {}
    fake_algorithm = types.ModuleType("ceshi_with_recognition1")

    def fake_make_options(cf, _doa, _pw, _toa_scale):
        captured["make_options_cf"] = cf.tolist()
        return object()

    def fake_parse_inputs(_defaults, opt, *_args):
        return _defaults, opt

    def fake_recognize(labels, _toa_us, _toa_raw, _original_rows, cf, *_args):
        captured["labels"] = labels.tolist()
        captured["recognition_cf"] = cf.tolist()
        return ["Model-A", "Model-B"], [], []

    fake_algorithm.make_options = fake_make_options
    fake_algorithm.parse_inputs = fake_parse_inputs
    fake_algorithm.recognize_and_update_database = fake_recognize
    monkeypatch.setitem(sys.modules, "ceshi_with_recognition1", fake_algorithm)

    native = pd.DataFrame(
        {
            "TOA": [0.001, 0.002, 0.003],
            "CF": [9000.0, 10000.0, 9001.0],
            "DOA": [10.0, 20.0, 10.1],
            "PW": [1.0, 2.0, 1.1],
            "PA": [-30.0, -40.0, -31.0],
        }
    )

    models = module._recognize_existing_clusters(
        native,
        np.asarray([5, 9, 5], dtype=np.int32),
        [],
        tmp_path / "radar_database.mat",
        tmp_path,
    )

    assert captured["make_options_cf"] == [9.0, 10.0, 9.001]
    assert captured["recognition_cf"] == [9.0, 10.0, 9.001]
    assert captured["labels"] == [1, 2, 1]
    assert models == {5: "Model-A", 9: "Model-B"}


def test_chengdian2_requires_sorted_cluster_input(tmp_path: Path):
    module = _load_module(ROOT / "algorithms" / "chengdian2_identify" / "main.py", "chengdian2_identify_main")

    df = pd.DataFrame(
        {
            "TOA": [1.0],
            "DOA": [2.0],
            "CF": [3.0],
            "PW": [4.0],
            "PA": [5.0],
        }
    )

    with pytest.raises(ValueError, match="sorting result"):
        module._prepare_model_frame(df)


def test_zhongshan_sorting_remaps_clusters_to_one_based():
    module = _load_module(ROOT / "algorithms" / "zhongshan_sorting" / "main.py", "zhongshan_sorting_main")

    remapped = module._remap_cluster_labels([0, 2, 2, 5, 0, 9])
    assert remapped.tolist() == [0, 1, 1, 2, 0, 3]
