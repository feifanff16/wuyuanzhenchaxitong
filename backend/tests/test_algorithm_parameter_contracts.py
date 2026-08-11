from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
ALGORITHMS = ROOT / "algorithms"
SIGNOFF = ROOT / "docs" / "acceptance" / "algorithm-parameter-signoff.md"


def _enabled_manifests():
    for path in sorted(ALGORITHMS.glob("*/manifest.json")):
        manifest = json.loads(path.read_text(encoding="utf-8"))
        if manifest.get("enabled") is not False:
            yield path, manifest


def test_all_enabled_manifest_params_normalize_to_editable_metadata():
    from app.utils.algorithm_params import normalize_parameter_contracts

    for path, manifest in _enabled_manifests():
        contracts = normalize_parameter_contracts(manifest)
        params = manifest.get("params") or {}
        defaults = manifest.get("param_metadata_defaults") or {}
        overrides = manifest.get("param_metadata") or {}
        assert set(contracts) == set(params), path
        for name, item in contracts.items():
            assert item["name"] == name
            assert item["type"] in {"integer", "number", "boolean", "string", "null"}
            assert item["default"] == params[name]
            # editable must reflect manifest: param-level override > defaults-level > True
            expected_editable = bool(
                overrides.get(name, {}).get("editable", defaults.get("editable", True))
            )
            assert item["editable"] is expected_editable, (
                f"{path}: {name} editable={item['editable']}, expected {expected_editable}"
            )
            assert item["label"]
            assert item["description"]
            # min/max 为可选字段，由 manifest param_metadata 定义


def test_normalization_respects_manifest_editable_field():
    from app.utils.algorithm_params import normalize_parameter_contracts

    manifest = {
        "enabled": True,
        "params": {"hidden_param": False, "visible_param": 1},
        "param_metadata_defaults": {
            "editable": False,
            "description": "默认说明",
        },
        "param_metadata": {
            "visible_param": {
                "editable": True,
                "type": "number",
                "label": "可见参数",
                "description": "覆盖说明",
            },
        },
    }

    contracts = normalize_parameter_contracts(manifest)

    # hidden_param: no override → use defaults.editable = False
    assert contracts["hidden_param"]["editable"] is False
    assert contracts["hidden_param"]["label"] == "hidden_param"

    # visible_param: override.editable = True
    assert contracts["visible_param"]["editable"] is True
    assert contracts["visible_param"]["label"] == "可见参数"


def test_parameter_matrix_lists_every_parameter_as_user_confirmed_editable():
    text = SIGNOFF.read_text(encoding="utf-8")
    assert "user_confirmed_all_editable" in text
    assert "全部开放编辑" in text
    assert "owner_blocked" not in text
    expected: set[tuple[str, str]] = set()
    for _path, manifest in _enabled_manifests():
        algorithm_id = manifest["algorithm_id"]
        for name in (manifest.get("params") or {}):
            expected.add((algorithm_id, name))
            assert f"| {algorithm_id} | {name} |" in text

    rows = []
    for line in text.splitlines():
        if not line.startswith("|") or line.startswith("|---") or line.startswith("| 算法 "):
            continue
        cells = [cell.strip() for cell in line.split("|")[1:-1]]
        if len(cells) == 11:
            rows.append(cells)
    actual = [(row[0], row[1]) for row in rows]
    assert len(actual) == len(expected), f"signoff rows {len(actual)} != manifest params {len(expected)}"
    assert len(set(actual)) == len(expected)
    assert set(actual) == expected

    for row in rows:
        parameter_name = row[1]
        assert row[4] in ("true", "false"), f"{row[0]}/{row[1]}: editable must be true or false"
        assert row[8] in ("是", "否"), f"{row[0]}/{row[1]}: 界面暴露 must be 是 or 否"
        assert row[9] == "用户确认"
        assert row[10] == "user_confirmed"
        code_location = row[7].strip("`")
        if code_location.startswith("未读取"):
            continue
        code_path = ROOT / code_location
        assert code_path.is_file(), code_location
        assert parameter_name in code_path.read_text(encoding="utf-8", errors="ignore"), (
            f"{row[0]}.{parameter_name} 未在 {code_location} 中读取"
        )


def test_non_default_cleaning_params_reach_lightweight_plugin(tmp_path):
    module_path = ALGORITHMS / "pdw_cleaning" / "main.py"
    spec = importlib.util.spec_from_file_location("pdw_cleaning_contract_test", module_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    input_file = tmp_path / "input.csv"
    pd.DataFrame(
        {
            "pulse_index": [0, 1, 2],
            "toa_s": [0.0, 0.0006, 0.0012],
            "rf_MHz": [1000.0, 1000.1, 999.9],
            "pw_us": [2.0, 2.1, 1.9],
            "pa_dBm": [-30.0, -30.1, -29.9],
            "doa_deg": [45.0, 45.1, 44.9],
        }
    ).to_csv(input_file, index=False)
    output_dir = tmp_path / "output"

    result = module.run({
        "input_file": str(input_file),
        "output_dir": str(output_dir),
        "params": {"structureGapThreshold": 0.001, "outlier_z_cutoff": 99.0},
    })

    cleaned = pd.read_csv(result["output_file"])
    assert len(cleaned) == 3


def test_parameter_api_updates_all_defined_fields_and_rejects_unknown_fields(
    admin_client,
    tmp_path,
    monkeypatch,
):
    from app.api import admin
    from app.core.config import settings

    monkeypatch.setattr(admin, "_project_root", lambda: tmp_path)
    monkeypatch.setattr(settings, "ALGORITHM_ROOT", str(tmp_path / "algorithms"))
    created = admin_client.post(
        "/api/admin/algorithms/remote",
        json={
            "algorithm_id": "parameter_contract_remote",
            "algorithm_name": "参数契约测试",
            "algorithm_type": "sorting",
            "agent_url": "http://127.0.0.1:19100",
            "params": {"threshold": 0.5, "fixed_mode": "safe"},
        },
    )
    assert created.status_code == 201
    param_schema = created.json()["algorithm"]["param_schema"]
    assert set(param_schema) == {"threshold", "fixed_mode"}
    assert all(item["editable"] is True for item in param_schema.values())
    updated = admin_client.put(
        "/api/admin/algorithms/parameter_contract_remote/params",
        json={"params": {"threshold": 0.7}},
    )
    assert updated.status_code == 200

    manifest_path = tmp_path / "algorithms" / "parameter_contract_remote" / "manifest.json"
    stored = json.loads(manifest_path.read_text(encoding="utf-8"))["params"]
    assert stored == {"threshold": 0.7, "fixed_mode": "safe"}

    rejected = admin_client.put(
        "/api/admin/algorithms/parameter_contract_remote/params",
        json={"params": {"not_declared": 1}},
    )
    assert rejected.status_code == 403
    assert "未在算法参数清单中定义" in rejected.json()["detail"]
