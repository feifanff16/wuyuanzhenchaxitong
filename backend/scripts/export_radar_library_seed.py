"""把已发布雷达型号库导出为可随源码分发的紧凑种子 JSON。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.database import SessionLocal
from app.models.radar_library import RadarLibraryVersion, RadarModelEntry
from app.services.radar_library import EXPECTED_INITIAL_MAPPING, load_seed_snapshot
from _safe_cli import bounded_cli_args, option, required_option


def main() -> int:
    cli_args = bounded_cli_args()
    args = type("Args", (), {})()
    args.version = option(cli_args, "--version", 1, int)
    args.output = required_option(cli_args, "--output", Path)
    db = SessionLocal()
    try:
        version = db.query(RadarLibraryVersion).filter(
            RadarLibraryVersion.version_no == args.version,
            RadarLibraryVersion.status.in_(("published", "archived")),
        ).first()
        if not version:
            raise SystemExit(f"radar library v{args.version} not found")
        models = db.query(RadarModelEntry).filter(
            RadarModelEntry.version_id == version.version_id
        ).order_by(RadarModelEntry.radar_id).all()
        mapping = {model.radar_id: model.canonical_name for model in models}
        if args.version == 1 and mapping != EXPECTED_INITIAL_MAPPING:
            raise SystemExit("v1 mapping does not match the frozen 1-19 baseline")
        payload = {
            "schema_version": 1,
            "version_no": version.version_no,
            "source_filename": version.source_filename,
            "source_sha256": version.source_sha256,
            "source_row_count": version.source_row_count,
            "models": [
                {
                    "radar_id": model.radar_id,
                    "canonical_name": model.canonical_name,
                    "platform_type": model.platform_type,
                    "model_no": model.model_no,
                    "sample_count": model.sample_count,
                    "features": model.features,
                }
                for model in models
            ],
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.output.with_suffix(args.output.suffix + ".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary.replace(args.output)
        load_seed_snapshot(args.output)
        print(f"{len(models)} models, {version.source_row_count} source rows")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
