"""Administrator endpoints for runtime inventory and two-phase cleanup."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.auth import require_admin
from app.core.config import settings
from app.core.database import get_db
from app.models.log import OperationLog
from app.models.user import User
from app.services.storage_policy import (
    StoragePolicy,
    execute_cleanup,
    load_cleanup_plan,
    plan_cleanup,
    save_cleanup_plan,
)


router = APIRouter(prefix="/api/admin/storage", tags=["存储管理"])


class CleanupRequest(BaseModel):
    dry_run: bool = True
    plan_id: str | None = None


def _policy() -> StoragePolicy:
    return StoragePolicy(
        lab_run_retention_days=settings.LAB_RUN_RETENTION_DAYS,
        lab_run_keep_per_user=settings.LAB_RUN_KEEP_PER_USER,
        lab_run_max_total_bytes=settings.LAB_RUN_MAX_TOTAL_BYTES,
        sorted_result_retention_days=settings.SORTED_RESULT_RETENTION_DAYS,
        validation_retention_days=settings.VALIDATION_RETENTION_DAYS,
    )


def _plan_payload(plan) -> dict:
    return {
        "plan_id": plan.plan_id,
        "root": str(plan.root),
        "created_at": plan.created_at.isoformat(),
        "delete_candidates": [
            {"path": str(item.path), "bytes": item.bytes, "reason": item.reason}
            for item in plan.delete_candidates
        ],
        "protected_paths": [str(path) for path in plan.protected_paths],
    }


@router.get("/inventory")
def storage_inventory(_user: User = Depends(require_admin)) -> dict:
    root = Path(settings.STORAGE_ROOT).resolve()
    categories: dict[str, dict[str, int]] = {}
    total_bytes = 0
    total_files = 0
    if root.is_dir():
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            size = path.stat().st_size
            category = path.relative_to(root).parts[0] if path.relative_to(root).parts else "root"
            entry = categories.setdefault(category, {"files": 0, "bytes": 0})
            entry["files"] += 1
            entry["bytes"] += size
            total_files += 1
            total_bytes += size
    return {
        "root": str(root),
        "files": total_files,
        "bytes": total_bytes,
        "categories": categories,
    }


@router.post("/cleanup")
def storage_cleanup(
    payload: CleanupRequest,
    request: Request,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    root = Path(settings.STORAGE_ROOT).resolve()
    plans = root / "cleanup_plans"
    if payload.dry_run:
        plan = plan_cleanup(root, _policy())
        save_cleanup_plan(plan, plans)
    else:
        if not payload.plan_id or not payload.plan_id.isalnum():
            raise HTTPException(400, "执行清理必须提供已审查的 plan_id")
        plan_path = plans / f"{payload.plan_id}.json"
        if not plan_path.is_file():
            raise HTTPException(404, "清理计划不存在")
        try:
            plan = load_cleanup_plan(plan_path, root)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise HTTPException(400, f"清理计划无效: {exc}") from exc

    result = execute_cleanup(plan, dry_run=payload.dry_run)
    db.add(
        OperationLog(
            user_id=user.user_id,
            action="storage_cleanup_dry_run" if payload.dry_run else "storage_cleanup_execute",
            target_type="storage",
            target_id=plan.plan_id[:64],
            detail=(
                f"targets={result.targets_planned}, deleted={result.targets_deleted}, "
                f"bytes={result.bytes_deleted}"
            ),
            ip_address=request.client.host if request.client else "",
            result="success" if not result.failures else "partial",
            error_message="; ".join(result.failures)[:1000] if result.failures else None,
        )
    )
    db.commit()
    response = _plan_payload(plan)
    response["result"] = asdict(result)
    return response
