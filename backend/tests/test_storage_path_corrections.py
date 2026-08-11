from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

from app.api import admin, results
from app.core.config import settings


ROOT = Path(__file__).resolve().parents[2]
ADAPTERS = (
    "chengdian1_identify",
    "chengdian1_sorting",
    "chengdian2_sorting",
    "zhongshan_sorting",
)


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("adapter_name", ADAPTERS)
def test_adapter_mpl_fallback_uses_managed_storage_root(
    adapter_name: str, storage_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = _load_module(
        f"storage_path_{adapter_name}", ROOT / "algorithms" / adapter_name / "main.py"
    )
    monkeypatch.delenv("MPLCONFIGDIR", raising=False)

    cache_dir = adapter.configure_mpl_config_dir({"storage_root": str(storage_root)})

    assert cache_dir == storage_root / "cache" / "matplotlib"
    assert cache_dir.is_dir()
    assert Path(os.environ["MPLCONFIGDIR"]) == cache_dir


@pytest.mark.parametrize("adapter_name", ADAPTERS)
def test_adapter_mpl_fallback_preserves_injected_value(
    adapter_name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = _load_module(
        f"storage_path_injected_{adapter_name}", ROOT / "algorithms" / adapter_name / "main.py"
    )
    injected = tmp_path / "injected_matplotlib"
    monkeypatch.setenv("MPLCONFIGDIR", str(injected))

    cache_dir = adapter.configure_mpl_config_dir({})

    assert cache_dir == injected
    assert Path(os.environ["MPLCONFIGDIR"]) == injected


@pytest.mark.parametrize("adapter_name", ADAPTERS)
def test_adapter_mpl_fallback_requires_managed_storage_root(
    adapter_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = _load_module(
        f"storage_path_missing_{adapter_name}", ROOT / "algorithms" / adapter_name / "main.py"
    )
    monkeypatch.delenv("MPLCONFIGDIR", raising=False)
    monkeypatch.delenv("PDW_RECON_STORAGE_ROOT", raising=False)

    with pytest.raises(ValueError, match="MPLCONFIGDIR.*storage_root"):
        adapter.configure_mpl_config_dir({})


def test_admin_runtime_fallback_directories_use_configured_storage_root(
    storage_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage_root))

    with admin.algorithm_upload_staging_dir() as stage_dir:
        assert stage_dir.parent == storage_root / "cache" / "algorithm_uploads"
        assert stage_dir.is_dir()

    class FakeSession:
        def __init__(self) -> None:
            self._pending_admin_file_logs = ["fallback audit line\n"]
            self.committed = False

        def commit(self) -> None:
            self.committed = True

    session = FakeSession()
    admin._commit_admin_audit(session)

    assert session.committed
    assert (storage_root / "system_logs" / "app.log").read_text(encoding="utf-8") == "fallback audit line\n"


def test_zhongshan_validation_directory_uses_configured_storage_root(
    storage_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_module(
        "validate_zhongshan_storage_path",
        ROOT / "backend" / "scripts" / "validate_zhongshan_sorting.py",
    )
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage_root))

    run_dir = module.default_validation_dir("20260727_120000")

    assert run_dir == storage_root / "validation" / "zhongshan_sorting" / "20260727_120000"
    assert run_dir.is_relative_to(storage_root)


def test_chengdian2_direct_default_directory_uses_configured_storage_root(
    storage_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_module(
        "chengdian2_direct_storage_path",
        ROOT / "backend" / "scripts" / "run_chengdian2_direct.py",
    )
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage_root))

    output_dir = module.default_output_dir("20260727_120000")

    assert output_dir == storage_root / "validation" / "chengdian2_direct" / "20260727_120000"
    assert output_dir.is_relative_to(storage_root)


def test_derived_summary_uses_configured_storage_root(
    storage_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage_root))

    output_path = results._write_derived_summary([{"radar_type": "test"}])

    assert output_path == storage_root / "derived_results" / "chengdian2_direct_recognition_summary.csv"
    assert output_path.exists()
    assert output_path.is_relative_to(storage_root)
