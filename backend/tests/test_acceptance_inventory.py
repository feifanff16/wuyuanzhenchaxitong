from __future__ import annotations

import json
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ALGORITHMS_ROOT = PROJECT_ROOT / "algorithms"
MATRIX_PATH = PROJECT_ROOT / "docs" / "acceptance" / "verification-matrix.md"
REGISTRY_PATH = ALGORITHMS_ROOT / "algorithm_registry.json"
SMOKE_EVIDENCE_PATH = (
    PROJECT_ROOT
    / "docs"
    / "acceptance"
    / "evidence"
    / "enabled-algorithm-smoke-20260719.json"
)
VALID_TYPES = {"clean", "sorting", "recognition"}
VALID_SMOKE_STATUSES = {
    "success",
    "model_missing",
    "data_incompatible",
    "algorithm_error",
}
INVENTORY_COLUMNS = [
    "algorithm_id",
    "type",
    "enabled",
    "default",
    "model_ready",
    "contract_test",
    "smoke_test",
]
CHECKLIST_COLUMNS = ["#", "清单项", "状态", "备注"]
CHECKLIST_STATUSES = {
    "implemented",
    "needs_fix",
    "needs_runtime_verification",
    "owner_blocked",
}
MODEL_MATERIAL_KEYS = {
    "model_path",
    "metadata_path",
    "database_file",
    "library_summary_csv",
    "library_modes_csv",
}


def enabled_manifests() -> list[tuple[Path, dict]]:
    manifests: list[tuple[Path, dict]] = []
    for manifest_path in sorted(ALGORITHMS_ROOT.glob("*/manifest.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("enabled") is True:
            manifests.append((manifest_path, manifest))
    return manifests


def markdown_cells(line: str) -> list[str]:
    stripped = line.strip()
    assert stripped.startswith("|") and stripped.endswith("|"), line
    return [cell.strip() for cell in stripped[1:-1].split("|")]


def markdown_table_rows(markdown: str, columns: list[str]) -> list[dict[str, str]]:
    lines = markdown.splitlines()
    header_positions = [
        index
        for index, line in enumerate(lines)
        if line.strip().startswith("|") and markdown_cells(line) == columns
    ]
    assert len(header_positions) == 1, f"expected one table with columns {columns}"

    header_index = header_positions[0]
    assert header_index + 1 < len(lines), "markdown table separator is missing"
    separator = markdown_cells(lines[header_index + 1])
    assert len(separator) == len(columns)
    assert all(cell and set(cell) == {"-"} for cell in separator)

    rows: list[dict[str, str]] = []
    for line in lines[header_index + 2 :]:
        if not line.strip().startswith("|"):
            break
        cells = markdown_cells(line)
        assert len(cells) == len(columns), f"unexpected table width: {line}"
        rows.append(dict(zip(columns, cells, strict=True)))
    return rows


def expected_model_ready(manifest_path: Path, manifest: dict) -> bool:
    materials = [
        value
        for name, value in (manifest.get("params") or {}).items()
        if name in MODEL_MATERIAL_KEYS and isinstance(value, str) and value
    ]
    return all((manifest_path.parent / material).is_file() for material in materials)


def latest_smoke_statuses() -> dict[str, str]:
    assert SMOKE_EVIDENCE_PATH.is_file(), "tracked smoke evidence snapshot is missing"
    records = json.loads(SMOKE_EVIDENCE_PATH.read_text(encoding="utf-8"))
    statuses = {record["algorithm_id"]: record["status"] for record in records}
    assert len(statuses) == len(records), "smoke evidence contains duplicate algorithm IDs"
    assert all(status in VALID_SMOKE_STATUSES for status in statuses.values())
    return statuses


def assert_inventory_table_matches_manifests(
    markdown: str, manifests: list[tuple[Path, dict]]
) -> None:
    rows = markdown_table_rows(markdown, INVENTORY_COLUMNS)
    assert len(rows) == len(manifests)

    rows_by_id = {row["algorithm_id"]: row for row in rows}
    assert len(rows_by_id) == len(rows), "algorithm inventory contains duplicate IDs"
    assert set(rows_by_id) == {manifest["algorithm_id"] for _, manifest in manifests}

    registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    active_by_type = {
        "clean": registry.get("active_clean"),
        "sorting": registry.get("active_sorting"),
        "recognition": registry.get("active_recognition"),
    }
    smoke_statuses = latest_smoke_statuses()
    enabled_ids = {manifest["algorithm_id"] for _, manifest in manifests}
    # 烟测可能包含已禁用算法的历史记录；只要求所有启用算法有烟测记录
    assert enabled_ids.issubset(set(smoke_statuses)), (
        f"missing smoke for: {enabled_ids - set(smoke_statuses)}"
    )
    for manifest_path, manifest in manifests:
        algorithm_id = manifest["algorithm_id"]
        row = rows_by_id[algorithm_id]
        assert row == {
            "algorithm_id": algorithm_id,
            "type": manifest["algorithm_type"],
            "enabled": "true",
            "default": str(
                algorithm_id == active_by_type[manifest["algorithm_type"]]
            ).lower(),
            "model_ready": str(expected_model_ready(manifest_path, manifest)).lower(),
            "contract_test": "passed",
            "smoke_test": smoke_statuses[algorithm_id],
        }


def assert_checklist_table_is_valid(markdown: str) -> None:
    rows = markdown_table_rows(markdown, CHECKLIST_COLUMNS)
    assert len(rows) == 15
    assert [row["#"] for row in rows] == [str(number) for number in range(1, 16)]
    assert all(row["状态"] in CHECKLIST_STATUSES for row in rows)


def test_each_enabled_algorithm_has_manifest_entry_and_existing_entry_file():
    manifests = enabled_manifests()

    assert manifests, "at least one enabled algorithm manifest is required"
    for manifest_path, manifest in manifests:
        assert manifest.get("algorithm_id"), manifest_path
        assert manifest.get("algorithm_type") in VALID_TYPES, manifest_path
        entry_path = manifest_path.parent / manifest.get("entry", "main.py")
        assert entry_path.is_file(), entry_path


def test_inventory_validator_rejects_one_row_with_all_enabled_ids():
    manifests = enabled_manifests()
    malformed_matrix = "\n".join(
        [
            "| " + " | ".join(INVENTORY_COLUMNS) + " |",
            "| " + " | ".join(["---"] * len(INVENTORY_COLUMNS)) + " |",
            "| "
            + " | ".join(
                [
                    ",".join(manifest["algorithm_id"] for _, manifest in manifests),
                    "recognition",
                    "true",
                    "false",
                    "false",
                    "not_run",
                    "not_run",
                ]
            )
            + " |",
        ]
    )

    with pytest.raises(AssertionError):
        assert_inventory_table_matches_manifests(malformed_matrix, manifests)


def test_acceptance_matrix_has_exact_inventory_rows_and_values():
    assert MATRIX_PATH.is_file(), "acceptance matrix has not been generated"
    assert_inventory_table_matches_manifests(
        MATRIX_PATH.read_text(encoding="utf-8"), enabled_manifests()
    )


def test_checklist_validator_rejects_non_enumerated_status():
    rows = [
        f"| {number} | item-{number} | {'not_checked' if number == 15 else 'implemented'} | note |"
        for number in range(1, 16)
    ]
    malformed_matrix = "\n".join(
        [
            "| " + " | ".join(CHECKLIST_COLUMNS) + " |",
            "| " + " | ".join(["---"] * len(CHECKLIST_COLUMNS)) + " |",
            *rows,
        ]
    )

    with pytest.raises(AssertionError):
        assert_checklist_table_is_valid(malformed_matrix)


def test_acceptance_matrix_has_exactly_15_checklist_rows_with_valid_statuses():
    assert MATRIX_PATH.is_file(), "acceptance matrix has not been generated"
    assert_checklist_table_is_valid(MATRIX_PATH.read_text(encoding="utf-8"))
