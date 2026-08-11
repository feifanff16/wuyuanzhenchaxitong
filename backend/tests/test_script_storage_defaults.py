from __future__ import annotations

import importlib.util
from pathlib import Path

from app.core.config import settings


ROOT = Path(__file__).resolve().parents[2]


def _load_script(name: str):
    script = ROOT / "backend" / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_smoke_validation_directory_uses_configured_storage_root(
    storage_root: Path, monkeypatch
) -> None:
    module = _load_script("smoke_enabled_algorithms")
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage_root))

    run_dir = module.default_run_dir("20260727_120000")

    assert run_dir == storage_root / "validation" / "enabled_algorithm_smoke" / "20260727_120000"
    assert str(run_dir).startswith(str(storage_root))


def test_sample_data_directory_uses_configured_storage_root(
    storage_root: Path, monkeypatch
) -> None:
    module = _load_script("generate_pdw_data")
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage_root))

    output_dir = module.default_output_dir()

    assert output_dir == storage_root / "sample_data"
    assert str(output_dir).startswith(str(storage_root))
