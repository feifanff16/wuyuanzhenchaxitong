"""Pure-stdlib validation helpers for algorithm class metadata."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterable, Mapping


def load_radar_library_labels(path: str | Path) -> list[dict[str, object]]:
    labels_path = Path(path)
    if not labels_path.is_file():
        raise FileNotFoundError(f"雷达型号标签文件不存在: {labels_path}")
    with labels_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"radar_id", "canonical_name", "display_name", "library_version"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"雷达型号标签文件缺少字段: {sorted(missing)}")
        rows = list(reader)
    if not rows:
        raise ValueError("雷达型号标签文件为空")

    result: list[dict[str, object]] = []
    seen_ids: set[int] = set()
    versions: set[int] = set()
    for row in rows:
        try:
            radar_id = int(str(row["radar_id"]).strip())
            version = int(str(row["library_version"]).strip())
        except (TypeError, ValueError) as exc:
            raise ValueError("雷达型号标签文件含非法 radar_id 或 library_version") from exc
        canonical_name = str(row["canonical_name"] or "").strip()
        display_name = str(row["display_name"] or "").strip()
        if radar_id <= 0 or not canonical_name or not display_name:
            raise ValueError("雷达型号标签文件含空名称或非法 RadarID")
        if radar_id in seen_ids:
            raise ValueError(f"雷达型号标签文件存在重复 RadarID: {radar_id}")
        seen_ids.add(radar_id)
        versions.add(version)
        result.append(
            {
                "radar_id": radar_id,
                "canonical_name": canonical_name,
                "display_name": display_name,
                "enabled": str(row.get("enabled", "1")).strip().lower() not in {"0", "false", "no"},
                "library_version": version,
            }
        )
    if len(versions) != 1:
        raise ValueError("雷达型号标签文件混入多个版本")
    return result


def resolve_label_names(class_names: Iterable[str], labels_path: str | Path) -> list[int]:
    rows = load_radar_library_labels(labels_path)
    by_name: dict[str, set[int]] = {}
    for row in rows:
        radar_id = int(row["radar_id"])
        for field in ("canonical_name", "display_name"):
            by_name.setdefault(str(row[field]), set()).add(radar_id)

    radar_ids: list[int] = []
    for index, raw_name in enumerate(class_names):
        name = str(raw_name or "").strip()
        matches = by_name.get(name, set())
        if len(matches) != 1:
            reason = "存在歧义" if len(matches) > 1 else "不在型号库"
            raise ValueError(f"类别 {index} 的标签 {name!r} {reason}")
        radar_ids.append(next(iter(matches)))
    if len(set(radar_ids)) != len(radar_ids):
        raise ValueError("模型类别映射存在重复 RadarID")
    return radar_ids


def validate_label_ids(
    label_ids: Iterable[int],
    class_num: int,
    labels_path: str | Path,
) -> list[int]:
    radar_ids = [int(value) for value in label_ids]
    if len(radar_ids) != int(class_num):
        raise ValueError(f"label_ids 类别数 {len(radar_ids)} 与模型输出 {class_num} 不一致")
    if len(set(radar_ids)) != len(radar_ids):
        raise ValueError("label_ids 存在重复 RadarID")
    library_ids = {int(row["radar_id"]) for row in load_radar_library_labels(labels_path)}
    missing = sorted(set(radar_ids) - library_ids)
    if missing:
        raise ValueError(f"label_ids 中的 RadarID 不在型号库: {missing}")
    return radar_ids


def validate_indexed_label_names(
    indexed_names: Mapping[int, str],
    class_num: int,
    labels_path: str | Path,
) -> list[int]:
    expected_indexes = list(range(int(class_num)))
    if sorted(int(index) for index in indexed_names) != expected_indexes:
        raise ValueError(f"类别索引必须连续覆盖 0..{class_num - 1}")
    return resolve_label_names(
        [indexed_names[index] for index in expected_indexes],
        labels_path,
    )
