"""Admin APIs for algorithm, user, and system log management."""

from __future__ import annotations

import json
import logging
import re
import shutil
import tempfile
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from math import ceil
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Query, Request
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.auth import require_admin
from app.core.config import settings
from app.core.database import get_db
from app.core.security import hash_password, validate_password_policy
from app.models.algorithm import AlgorithmInfo
from app.models.log import OperationLog
from app.models.user import User
from app.schemas.algorithm import (
    AlgorithmDefaultRequest,
    AlgorithmEnableRequest,
    AlgorithmListItem,
    AlgorithmListResponse,
    AlgorithmMutationResponse,
    AlgorithmParamsUpdateRequest,
    AlgorithmTestResponse,
    RemoteAlgorithmRegisterRequest,
)
from app.schemas.common import AuditLogsResponse, MessageResponse, PaginatedResponse, PaginationInfo, UserIdMessageResponse
from app.schemas.user import UserCreate, UserPasswordUpdate, UserResponse, UserUpdate
from app.utils.algorithm_params import normalize_parameter_contracts

router = APIRouter(prefix="/api/admin", tags=["管理"], dependencies=[Depends(require_admin)])
logger = logging.getLogger(__name__)
_RETIRED_ALGORITHM_IDS = {"xidian_identify"}


def _project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _algorithm_upload_cache_dir() -> Path:
    path = Path(settings.STORAGE_ROOT) / "cache" / "algorithm_uploads"
    path.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def algorithm_upload_staging_dir():
    with tempfile.TemporaryDirectory(dir=_algorithm_upload_cache_dir()) as tmp:
        yield Path(tmp)


def _system_logs_dir() -> Path:
    path = Path(settings.STORAGE_ROOT) / "system_logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _algorithms_dir() -> Path:
    configured = Path(settings.ALGORITHM_ROOT).resolve()
    source_default = Path(__file__).resolve().parents[3] / "algorithms"
    return _project_root() / "algorithms" if configured == source_default.resolve() else configured


def _registry_path() -> Path:
    return _algorithms_dir() / "algorithm_registry.json"


def _load_registry_config() -> dict:
    path = _registry_path()
    if not path.exists():
        return {"active_sorting": "sorting_demo_v1", "active_recognition": "recognition_demo_v1", "params": {}}
    with path.open("r", encoding="utf-8") as source:
        return json.load(source)


def _save_registry_config(config: dict) -> None:
    path = _registry_path()
    payload = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
    _atomic_write_bytes(path, payload.encode("utf-8"))


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    """在同一目录中写临时文件后原子替换，避免留下半个 JSON。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.parent / f".{path.name}.{uuid4().hex}.tmp"
    try:
        temp_path.write_bytes(payload)
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def _capture_files(*paths: Path) -> dict[Path, bytes | None]:
    return {path: path.read_bytes() if path.exists() else None for path in paths}


def _restore_files(snapshot: dict[Path, bytes | None]) -> None:
    for path, payload in snapshot.items():
        if payload is None:
            path.unlink(missing_ok=True)
        else:
            _atomic_write_bytes(path, payload)


_SENSITIVE_TOKENS = (
    "password", "passwd", "token", "secret", "api_key", "api-key",
    "apikey", "authorization", "credential", "hash",
)


def _is_sensitive_param_name(name: str) -> bool:
    lowered = name.lower()
    return any(token in lowered for token in _SENSITIVE_TOKENS)


def _redact_audit_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): "[REDACTED]" if _is_sensitive_param_name(str(key)) else _redact_audit_value(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_audit_value(item) for item in value]
    return value


def _audit_json(value: Any) -> str:
    return json.dumps(_redact_audit_value(value), ensure_ascii=False)


def _safe_url_for_audit(value: str) -> str:
    """日志中保留节点位置，去掉 URL 用户信息、查询参数和 fragment。"""
    parsed = urlsplit(value)
    hostname = parsed.hostname or ""
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    try:
        netloc = f"{hostname}:{parsed.port}" if parsed.port else hostname
    except ValueError:
        netloc = hostname
    return urlunsplit((parsed.scheme, netloc, parsed.path, "", ""))


def _active_key(algorithm_type: str) -> str:
    if algorithm_type == "clean":
        return "active_clean"
    if algorithm_type == "sorting":
        return "active_sorting"
    if algorithm_type == "recognition":
        return "active_recognition"
    raise HTTPException(400, "unsupported algorithm type")


def _read_manifest(path: Path) -> dict:
    try:
        with path.open("r", encoding="utf-8") as source:
            manifest = json.load(source)
    except json.JSONDecodeError as exc:
        # 不把 json 解析细节抛给前端（暴露内部实现且对用户无意义）
        raise ValueError("manifest.json 不是有效的 JSON 文件，请检查格式") from exc
    if not isinstance(manifest, dict):
        raise ValueError("manifest.json 顶层必须是 JSON 对象")
    algorithm_id = manifest.get("algorithm_id")
    algorithm_type = manifest.get("algorithm_type")
    if not algorithm_id or algorithm_type not in {"clean", "sorting", "recognition"}:
        raise ValueError("manifest.json must include algorithm_id and algorithm_type=clean/sorting/recognition")
    return manifest


def _discover_manifests() -> list[tuple[Path, dict]]:
    manifests: list[tuple[Path, dict]] = []
    for manifest_path in _algorithms_dir().glob("*/manifest.json"):
        try:
            manifests.append((manifest_path.parent, _read_manifest(manifest_path)))
        except Exception:
            continue
    return manifests


def _upsert_algorithm(db: Session, plugin_dir: Path, manifest: dict, is_default: bool) -> AlgorithmInfo:
    algorithm_id = manifest["algorithm_id"]
    algo = db.query(AlgorithmInfo).filter(AlgorithmInfo.algorithm_id == algorithm_id).first()
    if not algo:
        algo = AlgorithmInfo(algorithm_id=algorithm_id)
        db.add(algo)

    algo.algorithm_name = manifest.get("algorithm_name", algorithm_id)
    algo.algorithm_type = manifest["algorithm_type"]
    algo.version = manifest.get("version", "unknown")
    algo.entry_point = manifest.get("entry", "main.py")
    algo.input_format = manifest.get("input_format")
    algo.output_format = manifest.get("output_format")
    algo.default_config = manifest.get("default_config")
    config = _load_registry_config()
    params = dict(manifest.get("params", {}) or {})
    params.update(config.get("params", {}).get(algorithm_id, {}) or {})
    algo.param_template = json.dumps(params, ensure_ascii=False)
    algo.enabled = manifest.get("enabled") is not False
    algo.is_default = is_default
    algo.description = manifest.get("description")
    algo.plugin_path = str(plugin_dir)
    return algo


def _sync_algorithms_from_manifests(db: Session) -> list[AlgorithmInfo]:
    config = _load_registry_config()
    active_by_type = {
        "clean": config.get("active_clean"),
        "sorting": config.get("active_sorting"),
        "recognition": config.get("active_recognition"),
    }
    discovered_ids: set[str] = set()
    for plugin_dir, manifest in _discover_manifests():
        discovered_ids.add(manifest["algorithm_id"])
        _upsert_algorithm(db, plugin_dir, manifest, manifest["algorithm_id"] == active_by_type.get(manifest["algorithm_type"]))

    # 明确退役的算法不能仅隐藏在文件系统层；同步时一并清除历史数据库条目。
    db.query(AlgorithmInfo).filter(
        AlgorithmInfo.algorithm_id.in_(_RETIRED_ALGORITHM_IDS)
    ).delete(synchronize_session=False)

    db.commit()
    if not discovered_ids:
        return []
    return (
        db.query(AlgorithmInfo)
        .filter(AlgorithmInfo.algorithm_id.in_(discovered_ids))
        .order_by(AlgorithmInfo.algorithm_type, AlgorithmInfo.algorithm_id)
        .all()
    )


def _algorithm_item(algo: AlgorithmInfo) -> AlgorithmListItem:
    manifest = {}
    manifest_path = Path(algo.plugin_path or "") / "manifest.json"
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}
    params = {}
    try:
        params = json.loads(algo.param_template or "{}")
    except Exception:
        params = {}
    return AlgorithmListItem(
        algorithm_id=algo.algorithm_id,
        algorithm_name=algo.algorithm_name,
        algorithm_type=algo.algorithm_type,
        version=algo.version,
        enabled=algo.enabled,
        is_default=algo.is_default,
        description=algo.description,
        runtime=manifest.get("runtime", "python"),
        agent_url=(manifest.get("remote") or {}).get("agent_url"),
        params=params,
        param_schema=normalize_parameter_contracts(manifest),
    )


def _safe_algorithm_dir_name(algorithm_id: str) -> str:
    safe_dir_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", algorithm_id).strip("._")
    if not safe_dir_name:
        raise HTTPException(400, "algorithm_id cannot be used as directory name")
    return safe_dir_name


def _append_admin_log(
    db: Session,
    user: User,
    action: str,
    target_type: str,
    target_id: str,
    detail: str,
    request: Request | None = None,
    *,
    result: str = "success",
    before_value: str | None = None,
    after_value: str | None = None,
    error_message: str | None = None,
) -> None:
    """Stage an administrator operation for DB persistence and post-commit file mirroring.

    新增字段（todo #5）：result（success/failed）、before_value/after_value（变化前后）、
    error_message（失败原因），便于审计追溯历史操作及结果。
    """
    ip_address = request.client.host if request and request.client else ""
    db.add(OperationLog(
        user_id=user.user_id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        detail=detail,
        ip_address=ip_address,
        result=result,
        before_value=before_value,
        after_value=after_value,
        error_message=error_message,
    ))

    timestamp = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    line = (
        f"[{timestamp}] [INFO] 管理员操作 user={user.username} user_id={user.user_id} action={action} "
        f"target={target_type}:{target_id} result={result} ip={ip_address} detail={detail}\n"
    )
    pending = list(getattr(db, "_pending_admin_file_logs", []))
    pending.append(line)
    setattr(db, "_pending_admin_file_logs", pending)


def _commit_admin_audit(db: Session) -> None:
    """先提交 DB 业务与审计，成功后再写 fallback 文件镜像。"""
    pending = list(getattr(db, "_pending_admin_file_logs", []))
    try:
        db.commit()
    except Exception:
        setattr(db, "_pending_admin_file_logs", [])
        raise
    setattr(db, "_pending_admin_file_logs", [])
    if not pending:
        return
    try:
        log_dir = _system_logs_dir()
        with (log_dir / "app.log").open("a", encoding="utf-8") as target:
            target.writelines(pending)
    except OSError:
        # DB 是权威审计源；文件镜像失败不能将已提交的业务伪装成回滚。
        logger.exception("审计数据已入库，但 fallback 文件镜像写入失败")


def _raise_admin_failure(
    db: Session,
    user: User,
    request: Request,
    action: str,
    target_type: str,
    target_id: str,
    status_code: int,
    message: str,
) -> NoReturn:
    """在抛出可预期业务异常前持久化失败审计。

    该帮助函数只能在业务对象发生修改之前调用，避免失败日志的 commit
    意外提交尚未完成的业务变更。
    """
    _append_admin_log(
        db,
        user,
        action,
        target_type,
        target_id,
        f"{action} 失败：{message}",
        request,
        result="failed",
        error_message=message,
    )
    _commit_admin_audit(db)
    raise HTTPException(status_code=status_code, detail=message)


def _validate_user_role(role: str | None) -> None:
    if role is not None and role not in {"user", "admin"}:
        raise HTTPException(400, "角色必须是 user / admin")


def _ensure_user_can_be_deleted(db: Session, user: User, current_user: User) -> None:
    if user.user_id == current_user.user_id:
        raise HTTPException(403, "不能删除自己的账号")
    if user.role == "admin":
        admins = db.query(User).filter(User.role == "admin", User.user_id != user.user_id).count()
        if admins == 0:
            raise HTTPException(403, "不能删除最后一个管理员账号")


def _safe_extract_zip(zip_path: Path, target_dir: Path) -> None:
    """安全解压 ZIP：路径遍历防护 + 大小限制 + 文件数限制。"""
    MAX_TOTAL_SIZE = 500 * 1024 * 1024  # 500MB
    MAX_FILE_COUNT = 1000
    target_root = target_dir.resolve()
    with zipfile.ZipFile(zip_path) as archive:
        members = archive.infolist()
        if len(members) > MAX_FILE_COUNT:
            raise HTTPException(400, f"ZIP 文件包含过多文件（{len(members)}>{MAX_FILE_COUNT}）")
        total_size = sum(m.file_size for m in members)
        if total_size > MAX_TOTAL_SIZE:
            raise HTTPException(400, f"ZIP 解压后总大小超限（{total_size // 1024 // 1024}MB > {MAX_TOTAL_SIZE // 1024 // 1024}MB）")
        for member in members:
            member_path = (target_dir / member.filename).resolve()
            try:
                member_path.relative_to(target_root)
            except ValueError:
                raise HTTPException(400, "ZIP 文件包含不安全路径")
        archive.extractall(target_dir)


def _locate_manifest(extracted_dir: Path) -> Path:
    root_manifest = extracted_dir / "manifest.json"
    if root_manifest.exists():
        return root_manifest
    manifests = list(extracted_dir.glob("*/manifest.json"))
    if len(manifests) == 1:
        return manifests[0]
    if not manifests:
        raise HTTPException(400, "算法包缺少 manifest.json")
    raise HTTPException(400, "算法包中存在多个 manifest.json，请只上传一个算法")


@router.get("/algorithms", response_model=AlgorithmListResponse)
def list_algorithms(db: Session = Depends(get_db)):
    algorithms = _sync_algorithms_from_manifests(db)
    return {"algorithms": [_algorithm_item(a) for a in algorithms]}


@router.post("/algorithms/upload", response_model=AlgorithmMutationResponse, status_code=201)
def upload_algorithm(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    filename = file.filename or ""
    if not filename.lower().endswith(".zip"):
        _raise_admin_failure(
            db, current_user, request, "upload_algorithm", "algorithm_package",
            filename or "(empty)", 400, "请上传 .zip 算法包",
        )

    algorithms_dir = _algorithms_dir()
    algorithms_dir.mkdir(parents=True, exist_ok=True)

    with algorithm_upload_staging_dir() as tmp_dir:
        zip_path = tmp_dir / "algorithm.zip"
        with zip_path.open("wb") as target:
            shutil.copyfileobj(file.file, target)

        extracted_dir = tmp_dir / "extracted"
        extracted_dir.mkdir()
        try:
            _safe_extract_zip(zip_path, extracted_dir)
        except zipfile.BadZipFile:
            _raise_admin_failure(
                db, current_user, request, "upload_algorithm", "algorithm_package",
                filename, 400, "算法包不是有效 ZIP 文件",
            )
        except HTTPException as exc:
            _raise_admin_failure(
                db, current_user, request, "upload_algorithm", "algorithm_package",
                filename, exc.status_code, str(exc.detail),
            )

        try:
            manifest_path = _locate_manifest(extracted_dir)
        except HTTPException as exc:
            _raise_admin_failure(
                db, current_user, request, "upload_algorithm", "algorithm_package",
                filename, exc.status_code, str(exc.detail),
            )
        try:
            manifest = _read_manifest(manifest_path)
        except ValueError as exc:
            _raise_admin_failure(
                db, current_user, request, "upload_algorithm", "algorithm_package",
                filename, 400, str(exc),
            )

        algorithm_id = manifest["algorithm_id"]
        safe_dir_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", algorithm_id).strip("._")
        if not safe_dir_name:
            _raise_admin_failure(
                db, current_user, request, "upload_algorithm", "algorithm",
                algorithm_id, 400, "algorithm_id 不能作为文件夹名称",
            )

        target_dir = algorithms_dir / safe_dir_name
        stage_dir = algorithms_dir / f".{safe_dir_name}.stage-{uuid4().hex}"
        shutil.copytree(manifest_path.parent, stage_dir)

    snapshot = _capture_files(_registry_path())
    backup_dir = algorithms_dir / f".{safe_dir_name}.backup-{uuid4().hex}"
    had_existing_target = target_dir.exists()
    try:
        if had_existing_target:
            target_dir.replace(backup_dir)
        stage_dir.replace(target_dir)
        config = _load_registry_config()
        config.setdefault("params", {}).setdefault(algorithm_id, {})
        _save_registry_config(config)
        algo = _upsert_algorithm(db, target_dir, manifest, False)
        _append_admin_log(
            db, current_user, "upload_algorithm", "algorithm", algorithm_id,
            f"上传并注册算法 {algo.algorithm_name}", request,
            after_value=_audit_json({"filename": filename, "algorithm_id": algorithm_id}),
        )
        _commit_admin_audit(db)
    except Exception:
        db.rollback()
        _restore_files(snapshot)
        if target_dir.exists():
            shutil.rmtree(target_dir)
        if had_existing_target and backup_dir.exists():
            backup_dir.replace(target_dir)
        if stage_dir.exists():
            shutil.rmtree(stage_dir)
        raise
    if backup_dir.exists():
        try:
            shutil.rmtree(backup_dir)
        except OSError:
            logger.exception("清理算法上传备份目录失败: %s", backup_dir)
    return {"message": "算法已上传并注册", "algorithm": _algorithm_item(algo)}


@router.post("/algorithms/remote", response_model=AlgorithmMutationResponse, status_code=201)
def register_remote_algorithm(
    data: RemoteAlgorithmRegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    if data.algorithm_type not in {"clean", "sorting", "recognition"}:
        _raise_admin_failure(
            db, current_user, request, "register_remote_algorithm", "algorithm",
            data.algorithm_id, 400, "algorithm_type must be clean/sorting/recognition",
        )
    algorithms_dir = _algorithms_dir()
    try:
        target_dir = algorithms_dir / _safe_algorithm_dir_name(data.algorithm_id)
    except HTTPException as exc:
        _raise_admin_failure(
            db, current_user, request, "register_remote_algorithm", "algorithm",
            data.algorithm_id or "(empty)", exc.status_code, str(exc.detail),
        )
    target_existed = target_dir.exists()
    manifest_path = target_dir / "manifest.json"
    snapshot = _capture_files(_registry_path(), manifest_path)
    manifest = {
        "algorithm_id": data.algorithm_id,
        "algorithm_name": data.algorithm_name,
        "algorithm_type": data.algorithm_type,
        "version": data.version,
        "runtime": "remote_agent",
        "entry": data.remote_entry or data.algorithm_id,
        "input_format": data.input_format,
        "output_format": data.output_format or f"{data.algorithm_type}_result_csv",
        "params": data.params,
        "param_metadata_defaults": {
            "editable": True,
            "description": "可编辑运行参数",
        },
        "description": data.description,
        "remote": {
            "agent_url": data.agent_url.rstrip("/"),
            "entry": data.remote_entry or data.algorithm_id,
        },
    }
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_bytes(
            manifest_path,
            (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        )
        config = _load_registry_config()
        config.setdefault("params", {})[data.algorithm_id] = data.params
        _save_registry_config(config)
        algo = _upsert_algorithm(db, target_dir, manifest, False)
        _append_admin_log(
            db, current_user, "register_remote_algorithm", "algorithm", data.algorithm_id,
            f"注册远程算法 {data.algorithm_name}", request,
            after_value=_audit_json({
                "algorithm_id": data.algorithm_id,
                "algorithm_type": data.algorithm_type,
                "agent_url": _safe_url_for_audit(data.agent_url.rstrip("/")),
            }),
        )
        _commit_admin_audit(db)
    except Exception:
        db.rollback()
        _restore_files(snapshot)
        if not target_existed and target_dir.exists():
            try:
                target_dir.rmdir()
            except OSError:
                logger.exception("回滚远程算法目录失败: %s", target_dir)
        raise
    return {"message": "remote algorithm registered", "algorithm": _algorithm_item(algo)}


@router.post("/algorithms/{algorithm_id}/test", response_model=AlgorithmTestResponse)
def test_algorithm(algorithm_id: str, db: Session = Depends(get_db)):
    _sync_algorithms_from_manifests(db)
    algo = db.query(AlgorithmInfo).filter(AlgorithmInfo.algorithm_id == algorithm_id).first()
    if not algo:
        raise HTTPException(404, "算法不存在")
    manifest_path = Path(algo.plugin_path or "") / "manifest.json"
    entry_path = Path(algo.plugin_path or "") / (algo.entry_point or "main.py")
    output_valid = manifest_path.exists() and entry_path.exists()
    return AlgorithmTestResponse(
        algorithm_id=algorithm_id,
        test_passed=output_valid,
        output_valid=output_valid,
        duration_s=0,
        log="manifest 和入口文件存在" if output_valid else "缺少 manifest.json 或入口文件",
    )


@router.put("/algorithms/{algorithm_id}/params", response_model=AlgorithmMutationResponse)
def update_algorithm_params(
    algorithm_id: str,
    data: AlgorithmParamsUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    _sync_algorithms_from_manifests(db)
    from app.services.algorithm_params_service import (
        apply_algorithm_params_update, audit_json,
    )
    try:
        algo, before_params, updated_params = apply_algorithm_params_update(
            db, algorithm_id, data.params,
        )
    except HTTPException as exc:
        _raise_admin_failure(
            db, current_user, request, "update_algorithm_params", "algorithm",
            algorithm_id, exc.status_code, str(exc.detail),
        )
    _append_admin_log(
        db, current_user, "update_algorithm_params", "algorithm", algorithm_id,
        f"修改算法 {algo.algorithm_name} 参数",
        request,
        before_value=audit_json(before_params),
        after_value=audit_json(updated_params),
    )
    _commit_admin_audit(db)
    return {"message": "algorithm params saved", "algorithm": _algorithm_item(algo)}


@router.put("/algorithms/{algorithm_id}/enable", response_model=MessageResponse)
def enable_algorithm(
    algorithm_id: str,
    data: AlgorithmEnableRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    _sync_algorithms_from_manifests(db)
    algo = db.query(AlgorithmInfo).filter(AlgorithmInfo.algorithm_id == algorithm_id).first()
    if not algo:
        _raise_admin_failure(
            db, current_user, request, "toggle_algorithm_enabled", "algorithm",
            algorithm_id, 404, "算法不存在",
        )
    if algo.is_default and not data.enabled:
        _raise_admin_failure(
            db, current_user, request, "toggle_algorithm_enabled", "algorithm",
            algorithm_id, 409, "默认算法不能直接禁用，请先设置其他默认算法",
        )

    before_enabled = bool(algo.enabled)
    manifest_path = Path(algo.plugin_path or "") / "manifest.json"
    snapshot = _capture_files(manifest_path)
    try:
        algo.enabled = data.enabled
        if manifest_path.exists():
            manifest = _read_manifest(manifest_path)
            manifest["enabled"] = data.enabled
            _atomic_write_bytes(
                manifest_path,
                (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
            )

        _append_admin_log(
            db, current_user, "toggle_algorithm_enabled", "algorithm", algorithm_id,
            f"{'启用' if data.enabled else '禁用'}算法 {algo.algorithm_name}",
            request,
            before_value=str(before_enabled),
            after_value=str(bool(data.enabled)),
        )
        _commit_admin_audit(db)
    except Exception:
        db.rollback()
        _restore_files(snapshot)
        raise
    return {"message": "状态已更新"}


@router.put("/algorithms/{algorithm_id}/default", response_model=MessageResponse)
def set_default_algorithm(
    algorithm_id: str,
    data: AlgorithmDefaultRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    _sync_algorithms_from_manifests(db)
    algo = db.query(AlgorithmInfo).filter(AlgorithmInfo.algorithm_id == algorithm_id).first()
    if not algo:
        _raise_admin_failure(
            db, current_user, request, "set_default_algorithm", "algorithm",
            algorithm_id, 404, "算法不存在",
        )
    if not algo.enabled:
        _raise_admin_failure(
            db, current_user, request, "set_default_algorithm", "algorithm",
            algorithm_id, 409, "不能将已禁用算法设为默认",
        )

    snapshot = _capture_files(_registry_path())
    try:
        if data.is_default:
            # 先记下原默认算法（用于 before_value）
            prev_default = db.query(AlgorithmInfo).filter(
                AlgorithmInfo.algorithm_type == algo.algorithm_type,
                AlgorithmInfo.is_default == True,  # noqa: E712
            ).first()
            prev_default_id = prev_default.algorithm_id if prev_default else None

            db.query(AlgorithmInfo).filter(
                AlgorithmInfo.algorithm_type == algo.algorithm_type,
                AlgorithmInfo.algorithm_id != algorithm_id,
            ).update({"is_default": False})
            config = _load_registry_config()
            config[_active_key(algo.algorithm_type)] = algorithm_id
            config.setdefault("params", {}).setdefault(algorithm_id, {})
            _save_registry_config(config)

        algo.is_default = data.is_default
        _append_admin_log(
            db, current_user, "set_default_algorithm", "algorithm", algorithm_id,
            f"设置算法 {algo.algorithm_name} 为默认（{algo.algorithm_type}）",
            request,
            before_value=locals().get("prev_default_id") if data.is_default else None,
            after_value=algorithm_id if data.is_default else None,
        )
        _commit_admin_audit(db)
    except Exception:
        db.rollback()
        _restore_files(snapshot)
        raise
    return {"message": "默认设置已更新"}


@router.get("/users", response_model=PaginatedResponse[UserResponse])
def list_users(
    page: int = 1,
    page_size: int = 20,
    keyword: str | None = Query(None, description="按用户名/显示名模糊查询"),
    role: str | None = Query(None, description="user / admin"),
    is_active: bool | None = Query(None),
    db: Session = Depends(get_db),
):
    page = max(1, page)
    page_size = min(max(1, page_size), 200)
    _validate_user_role(role)
    q = db.query(User)
    if keyword:
        like = f"%{keyword.strip()}%"
        q = q.filter(or_(User.username.like(like), User.display_name.like(like)))
    if role:
        q = q.filter(User.role == role)
    if is_active is not None:
        q = q.filter(User.is_active == is_active)
    total = q.count()
    items = q.order_by(User.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return PaginatedResponse(
        data=[UserResponse.model_validate(u) for u in items],
        pagination=PaginationInfo(page=page, page_size=page_size, total=total, total_pages=max(1, ceil(total / page_size))),
    )


@router.post("/users", response_model=UserResponse, status_code=201)
def create_user(
    data: UserCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    username = data.username.strip()
    try:
        _validate_user_role(data.role)
        if not username:
            raise HTTPException(400, "用户名不能为空")
        validate_password_policy(data.password)
        if db.query(User).filter(User.username == username).first():
            raise HTTPException(409, "用户名已存在")
    except ValueError as exc:
        _append_admin_log(
            db, current_user, "create_user", "user", username or "(empty)",
            f"新增用户失败：{exc}", request,
            result="failed", error_message=str(exc),
        )
        _commit_admin_audit(db)
        raise HTTPException(status_code=400, detail=str(exc))
    except HTTPException as exc:
        _append_admin_log(
            db, current_user, "create_user", "user", username or "(empty)",
            f"新增用户失败：{exc.detail}", request,
            result="failed", error_message=str(exc.detail),
        )
        _commit_admin_audit(db)
        raise
    user = User(
        username=username,
        password_hash=hash_password(data.password),
        display_name=data.display_name,
        role=data.role,
    )
    db.add(user)
    db.flush()
    _append_admin_log(
        db, current_user, "create_user", "user", user.username,
        f"新增用户 {user.username}，角色 {user.role}", request,
        after_value=json.dumps({
            "username": user.username,
            "display_name": user.display_name,
            "role": user.role,
            "is_active": bool(user.is_active),
        }, ensure_ascii=False),
    )
    _commit_admin_audit(db)
    db.refresh(user)
    return UserResponse.model_validate(user)


@router.get("/users/{user_id}", response_model=UserResponse)
def get_user(user_id: str, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.user_id == user_id).first()
    if not user:
        raise HTTPException(404, "用户不存在")
    return UserResponse.model_validate(user)


@router.put("/users/{user_id}", response_model=UserResponse)
def update_user(
    user_id: str,
    data: UserUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    try:
        _validate_user_role(data.role)
        user = db.query(User).filter(User.user_id == user_id).first()
        if not user:
            raise HTTPException(404, "用户不存在")
        if user.user_id == current_user.user_id and data.role and data.role != user.role:
            raise HTTPException(403, "不能修改自己的角色")
        if user.user_id == current_user.user_id and data.is_active is False:
            raise HTTPException(403, "不能禁用自己的账号")
    except HTTPException as exc:
        _raise_admin_failure(
            db, current_user, request, "update_user", "user", user_id,
            exc.status_code, str(exc.detail),
        )
    before = {"display_name": user.display_name, "role": user.role, "is_active": user.is_active}
    if data.role:
        user.role = data.role
    if data.is_active is not None:
        # 账号被禁用时递增 token_version，让该用户的所有现有 token 立即失效。
        if data.is_active is False and user.is_active:
            user.token_version = int(user.token_version or 0) + 1
        user.is_active = data.is_active
    if data.display_name is not None:
        user.display_name = data.display_name
    after = {"display_name": user.display_name, "role": user.role, "is_active": user.is_active}
    _append_admin_log(
        db, current_user, "update_user", "user", user_id,
        f"修改用户 {user.username}: {before} -> {after}", request,
        before_value=json.dumps(before, ensure_ascii=False),
        after_value=json.dumps(after, ensure_ascii=False),
    )
    _commit_admin_audit(db)
    db.refresh(user)
    return UserResponse.model_validate(user)


@router.put("/users/{user_id}/password", response_model=UserIdMessageResponse)
def reset_user_password(
    user_id: str,
    data: UserPasswordUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    try:
        validate_password_policy(data.password)
    except ValueError as exc:
        _raise_admin_failure(
            db, current_user, request, "reset_password", "user", user_id,
            400, str(exc),
        )
    user = db.query(User).filter(User.user_id == user_id).first()
    if not user:
        _raise_admin_failure(
            db, current_user, request, "reset_password", "user", user_id,
            404, "用户不存在",
        )
    user.password_hash = hash_password(data.password)
    # 同步递增 token_version，让被重置密码账号的所有历史 token 立即失效。
    user.token_version = int(user.token_version or 0) + 1
    _append_admin_log(db, current_user, "reset_password", "user", user_id, f"重置用户 {user.username} 密码", request)
    _commit_admin_audit(db)
    return {"message": "密码已重置", "user_id": user_id}


@router.delete("/users/{user_id}", response_model=UserIdMessageResponse)
def delete_user(
    user_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    user = db.query(User).filter(User.user_id == user_id).first()
    if not user:
        _raise_admin_failure(
            db, current_user, request, "delete_user", "user", user_id,
            404, "用户不存在",
        )
    try:
        _ensure_user_can_be_deleted(db, user, current_user)
    except HTTPException as exc:
        _raise_admin_failure(
            db, current_user, request, "delete_user", "user", user_id,
            exc.status_code, str(exc.detail),
        )
    detail = f"删除用户 username={user.username}, display_name={user.display_name or ''}, role={user.role}"
    _append_admin_log(db, current_user, "delete_user", "user", user_id, detail, request)
    db.delete(user)
    _commit_admin_audit(db)
    return {"message": "已删除", "user_id": user_id}


@router.get("/logs", response_model=AuditLogsResponse)
def get_system_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    action: str | None = Query(None, description="按操作类型过滤"),
    user: str | None = Query(None, description="按操作人用户名/ID模糊过滤"),
    user_id: str | None = Query(None, description="兼容旧版：按操作人用户名/ID模糊过滤"),
    result: str | None = Query(None, description="按结果过滤 success/failed"),
    db: Session = Depends(get_db),
):
    """查询历史操作日志（todo #5：能看到历史操作及对应结果，且不会被刷新掉）。

    优先查 OperationLog 表（结构化，含 result/before/after），文件日志作为 fallback。
    支持 action/操作人关键词/result 过滤 + 分页。操作人关键词会同时匹配用户名和 user_id，
    且使用包含匹配（输入一个字也能搜到）。
    """
    def _query_text(value: Any) -> str | None:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return None

    action_filter = _query_text(action)
    result_filter = _query_text(result)
    operator_keyword = _query_text(user) or _query_text(user_id) or ""

    def _like_pattern(value: str) -> str:
        # 把用户输入中的 LIKE 通配符按普通字符处理，避免 %/_ 造成意外扩大匹配范围。
        escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return f"%{escaped}%"

    # 先尝试从 DB 表查（结构化日志，含操作结果）
    try:
        q = db.query(OperationLog)
        if action_filter:
            q = q.filter(OperationLog.action == action_filter)
        if operator_keyword:
            pattern = _like_pattern(operator_keyword)
            q = q.outerjoin(User, OperationLog.user_id == User.user_id).filter(or_(
                OperationLog.user_id.ilike(pattern, escape="\\"),
                User.username.ilike(pattern, escape="\\"),
                User.display_name.ilike(pattern, escape="\\"),
            ))
        if result_filter:
            q = q.filter(OperationLog.result == result_filter)
        total = q.count()
        rows = (
            q.order_by(OperationLog.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        from app.models.user import User as _User
        user_map = {u.user_id: u.username for u in db.query(_User).all()}
        logs = []
        for row in rows:
            level = "ERROR" if row.result == "failed" else ("WARN" if row.result == "cancelled" else "INFO")
            created_at = row.created_at.isoformat() if row.created_at else ""
            target_type = row.target_type or ""
            target_id = row.target_id or ""
            logs.append({
                "time": row.created_at.strftime("%Y-%m-%d %H:%M:%S") if row.created_at else "",
                "created_at": created_at,
                "level": level,
                "msg": row.detail or "",
                "action": row.action,
                "target_type": target_type,
                "target_id": target_id,
                "target": f"{target_type}:{target_id}" if target_type else target_id,
                "user": user_map.get(row.user_id, row.user_id or ""),
                "user_id": row.user_id or "",
                "result": row.result or "success",
                "before_value": row.before_value,
                "after_value": row.after_value,
                "error_message": row.error_message,
                "ip": row.ip_address or "",
                "source": "db",
            })
        return {
            "logs": logs,
            "pagination": {
                "page": page, "page_size": page_size,
                "total": total, "total_pages": max(1, ceil(total / page_size)),
            },
            "source": "database",
        }
    except Exception:
        # DB 查询失败（表不存在等）→ fallback 到文件日志
        logger.exception("读取结构化审计日志失败，回退到文件日志")

    # Fallback：从文件日志读（旧部署可能还没有 OperationLog 数据）。
    # 回退数据也遵循与 DB 分支相同的字段、过滤和分页契约。
    log_dir = _system_logs_dir()
    logs: list[dict] = []
    paths = [log_dir / "app.log"] if (log_dir / "app.log").exists() else []
    if not paths and log_dir.exists():
        paths = sorted(log_dir.glob("*.log"), reverse=True)[:3]

    def _parse_outer_log_line(line: str) -> tuple[str, str, str] | None:
        if len(line) > 5000 or not line.startswith("["):
            return None
        first_end = line.find("]")
        if first_end <= 1 or first_end + 3 >= len(line) or line[first_end + 1:first_end + 3] != " [":
            return None
        second_end = line.find("]", first_end + 3)
        if second_end <= first_end + 3:
            return None
        return line[1:first_end], line[first_end + 3:second_end], line[second_end + 1:].strip()

    def _parse_audit_message(message: str) -> dict[str, str] | None:
        if len(message) > 5000 or not message.startswith("管理员操作 "):
            return None
        header, separator, detail = message.partition(" detail=")
        if not separator:
            return None
        values: dict[str, str] = {}
        for token in header.removeprefix("管理员操作 ").split():
            key, sep, value = token.partition("=")
            if sep:
                values[key] = value
        required = {"user", "action", "target", "result", "ip"}
        if not required.issubset(values):
            return None
        values["detail"] = detail
        return values
    for path in paths:
        with path.open("r", encoding="utf-8", errors="replace") as source:
            for raw_line in source:
                line = raw_line.strip()
                if not line:
                    continue
                outer = _parse_outer_log_line(line)
                if outer:
                    time_value, level, message = outer
                else:
                    time_value = ""
                    level = "ERROR" if "ERROR" in line else ("WARN" if "WARN" in line else "INFO")
                    message = line[:200]

                audit = _parse_audit_message(message)
                if audit:
                    username = audit["user"]
                    parsed_user_id = audit.get("user_id")
                    action_value = audit["action"]
                    target = audit["target"]
                    result_value = audit["result"]
                    ip_address = audit["ip"]
                    detail = audit["detail"]
                    user_id_value = parsed_user_id or ""
                    target_type, separator, target_id = target.partition(":")
                    if not separator:
                        target_type, target_id = "", target
                    error_message = detail if result_value == "failed" else None
                else:
                    username = ""
                    user_id_value = ""
                    action_value = "file_log"
                    target_type, target_id = "system_log", path.name
                    target = f"{target_type}:{target_id}"
                    result_value = "failed" if level == "ERROR" else ("cancelled" if level == "WARN" else "success")
                    ip_address = ""
                    detail = message
                    error_message = message if result_value == "failed" else None

                logs.append({
                    "time": time_value,
                    "created_at": time_value,
                    "level": level,
                    "msg": detail,
                    "action": action_value,
                    "target_type": target_type,
                    "target_id": target_id,
                    "target": target,
                    "user": username,
                    "user_id": user_id_value,
                    "result": result_value,
                    "before_value": None,
                    "after_value": None,
                    "error_message": error_message,
                    "ip": ip_address,
                    "source": "file",
                })

    logs.reverse()
    if action_filter:
        logs = [item for item in logs if item["action"] == action_filter]
    if operator_keyword:
        needle = operator_keyword.lower()
        logs = [
            item for item in logs
            if needle in str(item.get("user", "")).lower()
            or needle in str(item.get("user_id", "")).lower()
        ]
    if result_filter:
        logs = [item for item in logs if item["result"] == result_filter]

    total = len(logs)
    page_logs = logs[(page - 1) * page_size:page * page_size]
    return {
        "logs": page_logs,
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": max(1, ceil(total / page_size)),
        },
        "source": "file_fallback",
    }
