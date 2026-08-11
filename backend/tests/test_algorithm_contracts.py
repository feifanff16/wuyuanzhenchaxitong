from __future__ import annotations

import ast
import json
from pathlib import Path

from app.api.analysis import SORTING_OUTPUT_FIELDS


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ALGORITHMS_ROOT = PROJECT_ROOT / "algorithms"
PLATFORM_FIELDS = {
    "pulse_index",
    "toa_s",
    "rf_MHz",
    "pw_us",
    "pa_dBm",
    "doa_deg",
    "emitter_cluster_id",
    "confidence",
}


def enabled_manifests(algorithm_type: str) -> list[tuple[dict, Path]]:
    manifests: list[tuple[dict, Path]] = []
    for manifest_path in ALGORITHMS_ROOT.glob("*/manifest.json"):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("enabled") and manifest.get("algorithm_type") == algorithm_type:
            manifests.append((manifest, manifest_path.parent))
    return manifests


def parse_entry_ast(manifest: dict, plugin_dir: Path) -> ast.Module:
    entry_path = plugin_dir / manifest.get("entry", "main.py")
    return ast.parse(entry_path.read_text(encoding="utf-8"), filename=str(entry_path))


def literal_constant(module_ast: ast.Module, name: str):
    for node in module_ast.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(target, ast.Name) and target.id == name for target in targets):
                return ast.literal_eval(node.value)
    raise AssertionError(f"missing literal constant: {name}")


def _literal_required_collections(module_ast: ast.Module) -> list[set[str]]:
    required: list[set[str]] = []
    platform_names = {"toa_s", "toa_us", "rf_MHz", "pw_us", "pa_dBm", "doa_deg"}
    for node in ast.walk(module_ast):
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        names = [target.id for target in targets if isinstance(target, ast.Name)]
        if not any("required" in name.lower() for name in names):
            continue
        try:
            value = ast.literal_eval(node.value)
        except (ValueError, TypeError):
            continue
        if isinstance(value, (list, tuple, set)):
            columns = {item for item in value if isinstance(item, str)}
            if columns & platform_names:
                required.append(columns)
    return required


def test_enabled_sorting_plugins_declare_platform_output_contract():
    for manifest, plugin_dir in enabled_manifests("sorting"):
        module_ast = parse_entry_ast(manifest, plugin_dir)
        output_columns = literal_constant(module_ast, "OUTPUT_COLUMNS")
        assert PLATFORM_FIELDS <= set(output_columns), manifest["algorithm_id"]


def test_backend_contract_matches_adapter_contract():
    assert SORTING_OUTPUT_FIELDS == PLATFORM_FIELDS


def test_enabled_sorting_and_clean_plugins_require_toa_s_not_toa_us():
    plugins = enabled_manifests("sorting") + enabled_manifests("clean")
    for manifest, plugin_dir in plugins:
        module_ast = parse_entry_ast(manifest, plugin_dir)
        required_sets = _literal_required_collections(module_ast)
        if not required_sets:
            continue
        assert all("toa_us" not in columns for columns in required_sets), manifest["algorithm_id"]
        assert any("toa_s" in columns for columns in required_sets), manifest["algorithm_id"]


def test_enabled_recognition_plugins_accept_platform_toa_s():
    for manifest, plugin_dir in enabled_manifests("recognition"):
        module_ast = parse_entry_ast(manifest, plugin_dir)
        string_literals = {
            node.value
            for node in ast.walk(module_ast)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        }
        assert "toa_s" in string_literals, manifest["algorithm_id"]
        for required_columns in _literal_required_collections(module_ast):
            assert "toa_us" not in required_columns, manifest["algorithm_id"]
