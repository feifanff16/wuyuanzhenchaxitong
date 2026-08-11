from __future__ import annotations

import importlib.util
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "validate_zhongshan_sorting.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("validate_zhongshan_sorting", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_zhongshan_threshold_requires_full_96_percent():
    module = _load_script()
    assert module.acceptance_exit_code({"has_truth": True, "accuracy": 0.9600}) == 0
    assert module.acceptance_exit_code({"has_truth": True, "accuracy": 0.9599}) != 0
    assert module.acceptance_exit_code({"has_truth": True, "accuracy": 0.9500}) != 0
    assert module.acceptance_exit_code({"has_truth": True, "accuracy": 0.9499}) != 0
    assert module.acceptance_exit_code({"has_truth": False, "accuracy": None}) != 0
