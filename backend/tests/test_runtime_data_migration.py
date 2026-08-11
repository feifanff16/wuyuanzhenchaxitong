from __future__ import annotations

from pathlib import Path

from app.core.config import build_settings
from app.utils.digests import sha256_bytes, sha256_file
from scripts.migrate_runtime_data import copy_runtime_tree


def test_data_root_derives_external_storage_and_database(monkeypatch, tmp_path: Path) -> None:
    data_root = tmp_path / "PDWReconData"
    monkeypatch.setenv("DATA_ROOT", str(data_root))
    monkeypatch.delenv("STORAGE_ROOT", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    configured = build_settings()

    assert Path(configured.DATA_ROOT) == data_root.resolve()
    assert Path(configured.STORAGE_ROOT) == (data_root / "storage").resolve()
    assert configured.DATABASE_URL == f"sqlite:///{(data_root / 'storage' / 'pdw_recon.db').resolve().as_posix()}"


def test_explicit_storage_and_database_settings_remain_supported(
    monkeypatch, tmp_path: Path
) -> None:
    storage = tmp_path / "legacy-storage"
    database_url = f"sqlite:///{(tmp_path / 'legacy.db').as_posix()}"
    monkeypatch.setenv("DATA_ROOT", str(tmp_path / "external"))
    monkeypatch.setenv("STORAGE_ROOT", str(storage))
    monkeypatch.setenv("DATABASE_URL", database_url)

    configured = build_settings()

    assert Path(configured.STORAGE_ROOT) == storage.resolve()
    assert configured.DATABASE_URL == database_url


def test_runtime_migration_copies_and_verifies_without_removing_source(
    tmp_path: Path,
) -> None:
    source = tmp_path / "backend-storage"
    files = {
        "pdw_recon.db": b"database",
        "lab_runs/LAB_A/result.csv": b"a,b\n1,2\n",
        "tasks/TASK_A/source.csv": b"toa,rf\n1,2\n",
    }
    for relative, payload in files.items():
        path = source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    target = tmp_path / "external" / "storage"
    manifest = tmp_path / "migration.json"

    result = copy_runtime_tree(source, target, manifest)

    assert result.files_copied == 3
    assert result.hash_mismatches == ()
    assert source.is_dir()
    assert manifest.is_file()
    for relative, payload in files.items():
        copied = target / relative
        assert copied.read_bytes() == payload
        assert sha256_file(copied) == sha256_bytes(payload)


def test_runtime_migration_dry_run_has_no_filesystem_side_effects(tmp_path: Path) -> None:
    source = tmp_path / "backend-storage"
    source.mkdir()
    (source / "file.bin").write_bytes(b"payload")
    target = tmp_path / "external" / "storage"
    manifest = tmp_path / "migration.json"

    result = copy_runtime_tree(source, target, manifest, dry_run=True)

    assert result.files_planned == 1
    assert result.files_copied == 0
    assert not target.exists()
    assert not manifest.exists()
