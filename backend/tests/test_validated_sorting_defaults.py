"""已验证分选默认参数的清单、注册表与适配器契约。"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def _load_module(name: str, path: Path):
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_chengdian1_validated_defaults_are_exposed_and_registered():
    manifest = _json(ROOT / "algorithms/chengdian1_sorting/manifest.json")
    registry = _json(ROOT / "algorithms/algorithm_registry.json")
    expected = {
        "con_num": 2,
        "pulse_num_thr": 20,
        "jit_num": 1,
        "merge_doa": 0.3,
        "merge_pri": 0.05,
        "overlap": 0.25,
    }

    assert {key: manifest["params"][key] for key in expected} == expected
    registered = registry["params"]["chengdian1_sorting_v1"]
    assert {key: registered[key] for key in expected} == expected

    labels = {
        "merge_doa": "DOA合并门限 (°)",
        "merge_pri": "PRI合并门限",
        "overlap": "时间窗重叠率",
    }
    for key, label in labels.items():
        assert manifest["param_metadata"][key]["label"] == label
        assert manifest["param_metadata"][key].get("editable", True) is True


def test_chengdian1_adapter_forwards_merge_options():
    module = _load_module(
        "chengdian1_defaults_test",
        ROOT / "algorithms/chengdian1_sorting/main.py",
    )
    args = module._connect_args(
        {"merge_doa": 0.3, "merge_pri": 0.05, "overlap": 0.25}
    )
    options = dict(zip(args[8::2], args[9::2]))

    assert args[:8] == [0, 1000, 0.2, 2, 2, 20, 2000, 1]
    assert options["MergeDOA"] == 0.3
    assert options["MergePRI"] == 0.05
    assert options["Overlap"] == 0.25


def test_xidian_validated_defaults_are_registered_and_used_as_fallback(tmp_path):
    manifest = _json(
        ROOT / "algorithms/xidian_real_time_signal_sorting/manifest.json"
    )
    registry = _json(ROOT / "algorithms/algorithm_registry.json")
    expected = {
        "coarse_cluster_count": 16,
        "bgm_max_components": 2,
        "graph_edge_threshold": 0.88,
    }

    assert {key: manifest["params"][key] for key in expected} == expected
    registered = registry["params"]["xidian_sorting"]
    assert {key: registered[key] for key in expected} == expected

    module = _load_module(
        "xidian_defaults_test",
        ROOT / "algorithms/xidian_real_time_signal_sorting/main.py",
    )
    config = module._config_from_params(tmp_path, {})
    assert config.coarse_cluster_count == 16
    assert config.bgm_max_components == 2
    assert config.graph_edge_threshold == 0.88
    assert config.auto_search_enabled is False


def test_xidian_frontend_editable_parameter_scope_is_unchanged():
    manifest = _json(
        ROOT / "algorithms/xidian_real_time_signal_sorting/manifest.json"
    )
    editable = {
        name
        for name, metadata in manifest["param_metadata"].items()
        if metadata.get("editable", manifest["param_metadata_defaults"]["editable"])
    }
    assert editable == {
        "graph_edge_threshold",
        "group_min_compatibility",
        "max_dispersion_growth",
    }
