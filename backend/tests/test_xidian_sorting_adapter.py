""""西电分选适配器测试：EC_000 编号协议、参数传递、真值解耦。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
ALGO_DIR = ROOT / "algorithms" / "xidian_real_time_signal_sorting"


def load_adapter():
    sys.path.insert(0, str(ALGO_DIR))
    spec = importlib.util.spec_from_file_location(
        "xidian_sorting_adapter_test", ALGO_DIR / "main.py",
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_normal_clusters_start_at_ec_001():
    module = load_adapter()
    labels = module._platform_cluster_labels(np.array([0, 1, 0, 2], dtype=np.int32))
    assert labels == ["EC_001", "EC_002", "EC_001", "EC_003"]
    assert "EC_000" not in labels


def test_explicit_noise_sentinel_is_the_only_ec_000():
    module = load_adapter()
    labels = module._platform_cluster_labels(
        np.array([-1, 0, 2], dtype=np.int32),
        noise_label=-1,
    )
    assert labels == ["EC_000", "EC_001", "EC_003"]
