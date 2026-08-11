"""算法参数修改的公共业务逻辑。

抽出来供两个入口共用：
- /api/admin/algorithms/{id}/params（管理员，可改任意算法）
- /api/algorithms/{id}/params（普通用户，只能改本学校算法）

两个入口的鉴权在上层做，本模块只负责"业务校验 + 写文件 + 写 DB"。
"""

from __future__ import annotations

import json
from pathlib import Path

from app.core.config import settings
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.algorithm import AlgorithmInfo
from app.utils.algorithm_params import normalize_parameter_contracts, validate_parameter_values


def _algorithms_dir() -> Path:
    return Path(settings.ALGORITHM_ROOT)


def _registry_path() -> Path:
    return _algorithms_dir() / "algorithm_registry.json"


def _load_registry_config() -> dict:
    path = _registry_path()
    if not path.exists():
        return {"active_sorting": "sorting_demo_v1", "active_recognition": "recognition_demo_v1", "params": {}}
    with path.open("r", encoding="utf-8") as source:
        return json.load(source)


def _save_registry_config(config: dict) -> None:
    """原子写 registry 配置。"""
    import uuid
    path = _registry_path()
    payload = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
    try:
        temp_path.write_bytes(payload.encode("utf-8"))
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    import uuid
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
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


def _redact_sensitive(value: Any) -> Any:
    """脱敏：审计日志里不记录密码/token 等敏感字段的具体值。"""
    sensitive_tokens = (
        "password", "passwd", "token", "secret", "api_key", "api-key",
        "apikey", "authorization", "credential", "hash",
    )
    if isinstance(value, dict):
        return {
            str(key): "[REDACTED]" if any(token in str(key).lower() for token in sensitive_tokens) else _redact_sensitive(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_sensitive(item) for item in value]
    return value


def audit_json(value: Any) -> str:
    return json.dumps(_redact_sensitive(value), ensure_ascii=False)


def _validate_parameter_bounds(
    contracts: dict[str, dict[str, Any]],
    new_params: dict[str, Any],
) -> None:
    """Validate explicitly submitted values against manifest min/max contracts."""
    for name in new_params:
        contract = contracts.get(name) or {}
        if contract.get('editable') is False:
            raise HTTPException(403, f'参数 {name} 不可编辑')
    try:
        validate_parameter_values(contracts, new_params)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def apply_algorithm_params_update(
    db: Session,
    algorithm_id: str,
    new_params: dict[str, Any],
) -> tuple[AlgorithmInfo, dict, dict]:
    """应用算法参数更新。

    返回 (algo, before_params, updated_params)。
    校验失败抛 HTTPException；写文件失败回滚快照后抛原异常。
    调用方负责：①db.commit() ②写审计日志 ③返回响应。
    """
    algo = db.query(AlgorithmInfo).filter(AlgorithmInfo.algorithm_id == algorithm_id).first()
    if not algo:
        raise HTTPException(404, "算法不存在")

    try:
        before_params = json.loads(algo.param_template or "{}")
    except (TypeError, json.JSONDecodeError):
        before_params = {}

    manifest_path = Path(algo.plugin_path or "") / "manifest.json"
    manifest: dict = {}
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            manifest = {}

    contracts = normalize_parameter_contracts(manifest)
    unknown_names = sorted(name for name in new_params if name not in contracts)
    if unknown_names:
        raise HTTPException(403, f"参数未在算法参数清单中定义: {', '.join(unknown_names)}")
    _validate_parameter_bounds(contracts, new_params)

    updated_params = {
        name: before_params.get(name, contracts[name].get("default"))
        for name in contracts
    }
    updated_params.update(new_params)

    snapshot = _capture_files(_registry_path(), manifest_path)
    try:
        config = _load_registry_config()
        config.setdefault("params", {})[algorithm_id] = updated_params
        _save_registry_config(config)
        algo.param_template = json.dumps(updated_params, ensure_ascii=False)
        if manifest_path.exists():
            manifest["params"] = updated_params
            _atomic_write_bytes(
                manifest_path,
                (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
            )
    except Exception:
        db.rollback()
        _restore_files(snapshot)
        raise

    return algo, before_params, updated_params


def algorithm_item(algo: AlgorithmInfo) -> dict:
    """构造前端用的算法 item（字段与 admin._algorithm_item 一致）。

    关键：必须包含 param_schema 字段，前端验证页用它渲染参数表单
    （缺这个字段会显示"该算法未定义运行参数"）。
    """
    from app.utils.algorithm_params import normalize_parameter_contracts
    manifest = {}
    manifest_path = Path(algo.plugin_path or "") / "manifest.json"
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}
    try:
        params = json.loads(algo.param_template or "{}")
    except Exception:
        params = {}
    return {
        "algorithm_id": algo.algorithm_id,
        "algorithm_name": algo.algorithm_name,
        "algorithm_type": algo.algorithm_type,
        "version": algo.version,
        "enabled": algo.enabled,
        "is_default": algo.is_default,
        "description": algo.description,
        "runtime": manifest.get("runtime", "python"),
        "agent_url": (manifest.get("remote") or {}).get("agent_url"),
        "params": params,
        "param_schema": normalize_parameter_contracts(manifest),
    }
