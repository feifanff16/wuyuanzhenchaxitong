"""对每个已启用算法执行真实最小烟测，不修改默认算法或生产数据库。"""

from __future__ import annotations

import csv
import json
import math
import sys
import time
from datetime import datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings
from _safe_cli import bounded_cli_args, option


def default_run_dir(timestamp: str) -> Path:
    return Path(settings.STORAGE_ROOT) / "validation" / "enabled_algorithm_smoke" / timestamp


def classify_failure(error: BaseException) -> str:
    text = str(error).lower()
    if any(token in text for token in ("model", "weight", ".pth", ".pt", ".onnx", "checkpoint")) and any(
        token in text for token in ("missing", "not found", "does not exist", "不存在", "缺少", "未找到")
    ):
        return "model_missing"
    if any(token in text for token in ("column", "field", "input", "shape", "dtype", "字段", "数据", "格式")):
        return "data_incompatible"
    return "algorithm_error"


def write_smoke_input(path: Path, rows: int = 1024) -> None:
    headers = [
        "pulse_index", "toa_s", "toa_us", "rf_MHz", "pw_us", "pa_dBm", "doa_deg",
        "emitter_cluster_id", "true_emitter_id", "RadarID", "TOA", "DOA", "CF", "PW", "PA", "dzkd ID",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=headers)
        writer.writeheader()
        for index in range(rows):
            source = index % 4 + 1
            toa_s = index * 0.0001
            rf = 8200.0 + source * 120.0 + math.sin(index / 13.0) * 0.5
            pw = 1.2 + source * 0.4 + math.sin(index / 17.0) * 0.01
            doa = 20.0 + source * 25.0 + math.sin(index / 19.0) * 0.1
            pa = -40.0 + source * 2.0
            writer.writerow({
                "pulse_index": index,
                "toa_s": toa_s,
                "toa_us": toa_s * 1_000_000,
                "rf_MHz": rf,
                "pw_us": pw,
                "pa_dBm": pa,
                "doa_deg": doa,
                "emitter_cluster_id": f"EC_{source:03d}",
                "true_emitter_id": source,
                "RadarID": source,
                "TOA": toa_s,
                "DOA": doa,
                "CF": rf,
                "PW": pw,
                "PA": pa,
                "dzkd ID": source,
            })


def validate_success(plugin, result: dict) -> Path:
    from app.api.analysis import RECOGNITION_OUTPUT_FIELDS, SORTING_OUTPUT_FIELDS, _validate_csv_fields

    output_value = result.get("output_file")
    if not output_value:
        raise RuntimeError("algorithm returned no output_file (placeholder/invalid result)")
    output_file = Path(output_value)
    if not output_file.exists() or output_file.stat().st_size <= 0:
        raise RuntimeError("algorithm output_file is missing or empty")
    if plugin.algorithm_type == "sorting":
        _validate_csv_fields(output_file, SORTING_OUTPUT_FIELDS, plugin.algorithm_id)
    elif plugin.algorithm_type == "recognition":
        _validate_csv_fields(output_file, RECOGNITION_OUTPUT_FIELDS, plugin.algorithm_id)
    return output_file


def run_matrix(timeout_seconds: int) -> tuple[Path, list[dict]]:
    from app.api.analysis import _run_plugin
    from app.core.database import SessionLocal
    from app.services.recognition_normalization import (
        apply_radar_library_binding,
        bind_published_radar_library,
        normalize_recognition_output,
    )
    from app.utils.algorithm_registry import AlgorithmRegistry

    registry = AlgorithmRegistry(PROJECT_ROOT / "algorithms")
    db = SessionLocal()
    binding = bind_published_radar_library(db)
    run_dir = default_run_dir(datetime.now().strftime("%Y%m%d_%H%M%S"))
    run_dir.mkdir(parents=True, exist_ok=False)
    input_file = run_dir / "smoke_input.csv"
    write_smoke_input(input_file)
    records: list[dict] = []
    for plugin in sorted(registry.plugins.values(), key=lambda item: (item.algorithm_type, item.algorithm_id)):
        output_dir = run_dir / plugin.algorithm_type / plugin.algorithm_id
        output_dir.mkdir(parents=True, exist_ok=False)
        started = time.perf_counter()
        record = {
            "algorithm_id": plugin.algorithm_id,
            "algorithm_type": plugin.algorithm_type,
            "status": "algorithm_error",
            "duration_s": None,
            "output_file": None,
            "radar_library_version": None,
            "mapped_count": None,
            "unknown_count": None,
            "error": None,
        }
        try:
            params = dict(plugin.params)
            if plugin.algorithm_type == "recognition":
                params = apply_radar_library_binding(params, binding)
            result = _run_plugin(plugin, {
                "task_id": "SMOKE_ENABLED_ALGORITHMS",
                "run_id": f"SMOKE_{plugin.algorithm_id}",
                "input_file": str(input_file),
                "output_dir": str(output_dir),
                "params": params,
                "algorithm": plugin.manifest,
            }, "SMOKE_ENABLED_ALGORITHMS", timeout_seconds=timeout_seconds)
            if plugin.algorithm_type == "recognition":
                normalization = normalize_recognition_output(
                    db,
                    Path(result["output_file"]),
                    plugin.algorithm_id,
                    binding,
                )
                result["output_file"] = str(normalization.output_file)
                record["radar_library_version"] = normalization.radar_library_version
                record["mapped_count"] = normalization.mapped_count
                record["unknown_count"] = normalization.unknown_count
            output_file = validate_success(plugin, result)
            record["status"] = "success"
            record["output_file"] = str(output_file)
        except Exception as exc:  # 真实烟测需要将单算法失败记录后继续矩阵
            record["status"] = classify_failure(exc)
            record["error"] = str(exc)[:2000]
        record["duration_s"] = round(time.perf_counter() - started, 3)
        records.append(record)
        print(f"[{record['status']}] {plugin.algorithm_id} ({record['duration_s']}s)")

    db.close()

    (run_dir / "smoke_matrix.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = [
        "# 已启用算法真实最小烟测矩阵",
        "",
        f"- 运行时间：{datetime.now().astimezone().isoformat()}",
        "- 说明：未更改默认算法、registry 或生产数据库；占位结果不计成功。",
        "",
        "| algorithm_id | type | status | duration_s | output/error |",
        "|---|---|---|---:|---|",
    ]
    for item in records:
        detail = item["output_file"] or item["error"] or ""
        lines.append(
            f"| {item['algorithm_id']} | {item['algorithm_type']} | {item['status']} | "
            f"{item['duration_s']} | {str(detail).replace('|', '/').replace(chr(10), ' ')} |"
        )
    (run_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return run_dir, records


def main() -> int:
    cli_args = bounded_cli_args()
    args = type("Args", (), {})()
    args.timeout = option(cli_args, "--timeout", 300, int)
    run_dir, records = run_matrix(args.timeout)
    print(f"smoke report: {run_dir / 'report.md'}")
    return 0 if all(item["status"] == "success" for item in records) else 2


if __name__ == "__main__":
    raise SystemExit(main())
