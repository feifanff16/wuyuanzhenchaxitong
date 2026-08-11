from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ADAPTER_PATH = PROJECT_ROOT / "algorithms" / "xidian_cnn_transformer_identify" / "main.py"
MANIFEST_PATH = ADAPTER_PATH.parent / "manifest.json"
REGISTRY_PATH = PROJECT_ROOT / "algorithms" / "algorithm_registry.json"
ALGORITHM_ID = "xidian_cnn_transformer_identify"


class FakeModel:
    def __init__(self, num_classes: int) -> None:
        self.cfg = SimpleNamespace(num_classes=num_classes)
        self.classifier = SimpleNamespace(out_features=num_classes)

    def eval(self) -> None:
        pass


def _load_adapter():
    spec = importlib.util.spec_from_file_location("xidian_cnn_transformer_adapter_test", ADAPTER_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_input(path: Path) -> None:
    pd.DataFrame(
        [
            {
                "emitter_cluster_id": "EC_001",
                "toa_s": 0.001,
                "rf_MHz": 950.0,
                "pw_us": 1.2,
                "pa_dBm": -42.0,
                "doa_deg": 18.5,
            }
        ]
    ).to_csv(path, index=False, encoding="utf-8-sig")


def _config(tmp_path: Path, model_path: Path) -> dict:
    input_file = tmp_path / "sorting_result.csv"
    _write_input(input_file)
    labels_file = tmp_path / "radar_model_labels.csv"
    labels_file.write_text(
        "radar_id,canonical_name,display_name,platform_type,model_no,enabled,library_version\n"
        "1,Radar-A,Radar-A,other,1,1,1\n",
        encoding="utf-8",
    )
    return {
        "input_file": str(input_file),
        "output_dir": str(tmp_path / "output"),
        "params": {
            "model_path": str(model_path),
            "max_seq_len": 4,
            "_radar_library_labels_csv": str(labels_file),
        },
        "algorithm": {"algorithm_id": ALGORITHM_ID},
    }


def _assert_no_recognition_results(output_dir: str | Path) -> None:
    assert not list(Path(output_dir).rglob("*recognition_result.csv"))


def test_missing_weights_is_not_reported_as_success(tmp_path: Path) -> None:
    adapter = _load_adapter()
    config = _config(tmp_path, tmp_path / "missing-checkpoint.pth")

    with pytest.raises(FileNotFoundError, match="预训练权重"):
        adapter.run(config)

    _assert_no_recognition_results(config["output_dir"])


def test_checkpoint_without_class_names_fails_explicitly(tmp_path: Path, monkeypatch) -> None:
    adapter = _load_adapter()
    checkpoint_path = tmp_path / "checkpoint-without-class-names.pth"
    checkpoint_path.write_bytes(b"fake checkpoint")
    config = _config(tmp_path, checkpoint_path)

    fake_module = SimpleNamespace(
        load_checkpoint=lambda _path, _device: (FakeModel(1), {"config": {"num_classes": 1}}),
        _build_feature_matrix=lambda _rows, _max_seq_len: pytest.fail(
            "feature construction must not run without class_names"
        ),
        predict_radar_models=lambda *_args, **_kwargs: pytest.fail(
            "prediction must not run without class_names"
        ),
    )
    monkeypatch.setattr(adapter, "_load_original_module", lambda: fake_module)

    with pytest.raises(ValueError, match="class_names"):
        adapter.run(config)

    _assert_no_recognition_results(config["output_dir"])


def test_checkpoint_class_names_must_match_training_class_count(tmp_path: Path, monkeypatch) -> None:
    adapter = _load_adapter()
    checkpoint_path = tmp_path / "checkpoint-with-mismatched-classes.pth"
    checkpoint_path.write_bytes(b"fake checkpoint")
    config = _config(tmp_path, checkpoint_path)

    fake_module = SimpleNamespace(
        load_checkpoint=lambda _path, _device: (
            FakeModel(1),
            {"config": {"num_classes": 1}, "class_names": ["Radar-A", "Radar-B"]},
        ),
        _build_feature_matrix=lambda _rows, _max_seq_len: pytest.fail(
            "feature construction must not run with mismatched class metadata"
        ),
        predict_radar_models=lambda *_args, **_kwargs: pytest.fail(
            "prediction must not run with mismatched class metadata"
        ),
    )
    monkeypatch.setattr(adapter, "_load_original_module", lambda: fake_module)

    with pytest.raises(ValueError, match="num_classes"):
        adapter.run(config)


    _assert_no_recognition_results(config["output_dir"])


def test_class_names_match_loaded_model_when_checkpoint_omits_num_classes(
    tmp_path: Path, monkeypatch
) -> None:
    adapter = _load_adapter()
    checkpoint_path = tmp_path / "checkpoint-using-default-class-count.pth"
    checkpoint_path.write_bytes(b"fake checkpoint")
    config = _config(tmp_path, checkpoint_path)
    class_names = [f"Radar-{index:02d}" for index in range(13)]

    fake_module = SimpleNamespace(
        load_checkpoint=lambda _path, _device: (
            FakeModel(12),
            {"config": {}, "class_names": class_names},
        ),
        _build_feature_matrix=lambda _rows, _max_seq_len: pytest.fail(
            "feature construction must not run when model class count mismatches class_names"
        ),
        predict_radar_models=lambda *_args, **_kwargs: pytest.fail(
            "prediction must not run when model class count mismatches class_names"
        ),
    )
    monkeypatch.setattr(adapter, "_load_original_module", lambda: fake_module)

    with pytest.raises(ValueError, match="模型实际类别数"):
        adapter.run(config)

    _assert_no_recognition_results(config["output_dir"])


def test_numpy_mask_is_converted_to_boolean_tensor_for_inference(tmp_path: Path, monkeypatch) -> None:
    import torch

    adapter = _load_adapter()
    checkpoint_path = tmp_path / "minimal-checkpoint.pth"
    checkpoint_path.write_bytes(b"fake checkpoint")
    config = _config(tmp_path, checkpoint_path)
    observed: dict[str, torch.Tensor] = {}

    def build_feature_matrix(_rows, max_seq_len):
        assert max_seq_len == 4
        features = np.arange(32, dtype=np.float32).reshape(4, 8)
        mask = np.array([1, 1, 0, 0], dtype=np.uint8)
        return features, mask

    def predict_radar_models(_model, x, mask, class_names, confidence_threshold):
        observed["x"] = x.detach().cpu().clone()
        observed["mask"] = mask.detach().cpu().clone()
        assert class_names == ["Radar-A"]
        assert confidence_threshold == pytest.approx(0.60)
        return [{"class_index": 0, "radar_model": "Radar-A", "confidence": 0.91}]

    fake_module = SimpleNamespace(
        load_checkpoint=lambda _path, _device: (
            FakeModel(1),
            {"config": {"num_classes": 1}, "class_names": ["Radar-A"]},
        ),
        _build_feature_matrix=build_feature_matrix,
        predict_radar_models=predict_radar_models,
    )
    monkeypatch.setattr(adapter, "_load_original_module", lambda: fake_module)

    result = adapter.run(config)

    assert result["status"] == "success"
    assert observed["x"].shape == (1, 4, 8)
    assert observed["mask"].dtype is torch.bool
    assert observed["mask"].tolist() == [[True, True, False, False]]
    output = pd.read_csv(result["output_file"], encoding="utf-8-sig")
    assert output.loc[0, "radar_type"] == "Radar-A"
    assert output.loc[0, "predicted_radar_id"] == 1
    assert output.loc[0, "raw_class_index"] == 0
    assert output.loc[0, "confidence"] == pytest.approx(0.91)


def test_empty_cluster_prediction_fails_without_writing_results(tmp_path: Path, monkeypatch) -> None:
    adapter = _load_adapter()
    checkpoint_path = tmp_path / "minimal-checkpoint.pth"
    checkpoint_path.write_bytes(b"fake checkpoint")
    config = _config(tmp_path, checkpoint_path)

    fake_module = SimpleNamespace(
        load_checkpoint=lambda _path, _device: (
            FakeModel(1),
            {"config": {"num_classes": 1}, "class_names": ["Radar-A"]},
        ),
        _build_feature_matrix=lambda _rows, max_seq_len: (
            np.zeros((max_seq_len, 8), dtype=np.float32),
            np.ones((max_seq_len,), dtype=bool),
        ),
        predict_radar_models=lambda *_args, **_kwargs: [],
    )
    monkeypatch.setattr(adapter, "_load_original_module", lambda: fake_module)

    with pytest.raises(RuntimeError, match="未返回预测结果"):
        adapter.run(config)

    _assert_no_recognition_results(config["output_dir"])


def test_cnn_transformer_is_not_the_default_recognition_algorithm() -> None:
    registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))

    assert registry["active_recognition"] != ALGORITHM_ID


def test_manifest_does_not_advertise_placeholder_results() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    description = manifest["description"]

    assert "占位" not in description
    assert "预训练" in description
    assert "class_names" in description


def test_adapter_does_not_advertise_unused_batch_size() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))

    assert "batch_size" not in manifest["params"]
    assert "batch_size" not in registry["params"][ALGORITHM_ID]
    assert "batch_size" not in ADAPTER_PATH.read_text(encoding="utf-8")
