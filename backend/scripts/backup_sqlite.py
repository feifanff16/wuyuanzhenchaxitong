"""Create and verify an online SQLite backup."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.sqlite_maintenance import backup_sqlite, backup_then_checkpoint
from _safe_cli import bounded_cli_args, flag, option, required_option


def main() -> int:
    cli_args = bounded_cli_args()
    args = type("Args", (), {})()
    args.source_url = required_option(cli_args, "--source-url")
    args.destination = required_option(cli_args, "--destination", Path)
    args.overwrite = flag(cli_args, "--overwrite")
    args.checkpoint_after_backup = option(cli_args, "--checkpoint-after-backup")
    if args.checkpoint_after_backup not in (None, "PASSIVE", "TRUNCATE"):
        raise ValueError("--checkpoint-after-backup must be PASSIVE or TRUNCATE")
    if args.checkpoint_after_backup:
        result, checkpoint = backup_then_checkpoint(
            args.source_url,
            args.destination,
            mode=args.checkpoint_after_backup,
            overwrite=args.overwrite,
        )
    else:
        result = backup_sqlite(
            args.source_url,
            args.destination,
            overwrite=args.overwrite,
        )
        checkpoint = None
    payload = asdict(result)
    payload["source"] = str(result.source)
    payload["destination"] = str(result.destination)
    if checkpoint is not None:
        payload["checkpoint"] = asdict(checkpoint)
        payload["checkpoint"]["database"] = str(checkpoint.database)
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
