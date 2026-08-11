from __future__ import annotations

import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "backend" / "scripts" / "smoke_enabled_algorithms.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("smoke_enabled_algorithms", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_smoke_classification_contract_and_enabled_inventory():
    module = _load_script()
    assert module.classify_failure(FileNotFoundError("model weights not found")) == "model_missing"
    assert module.classify_failure(FileNotFoundError("未找到预训练权重 model.pth")) == "model_missing"
    assert module.classify_failure(ValueError("input missing column RF")) == "data_incompatible"
    assert module.classify_failure(RuntimeError("internal solver crashed")) == "algorithm_error"

    enabled_ids = {
        manifest["algorithm_id"]
        for path in (ROOT / "algorithms").glob("*/manifest.json")
        for manifest in [json.loads(path.read_text(encoding="utf-8"))]
        if manifest.get("enabled") is not False
    }
    assert len(enabled_ids) >= 8, f"expected at least 8 enabled algorithms, got {len(enabled_ids)}"
