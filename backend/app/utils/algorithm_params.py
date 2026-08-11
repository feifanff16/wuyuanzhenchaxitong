"""算法 manifest 参数元数据规范化。"""

from __future__ import annotations

from typing import Any


def _parameter_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    return "string"


def normalize_parameter_contracts(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """把 params 默认值与 manifest 元数据合并为稳定的界面契约。

    不推导算法语义或范围；未签字项明确保留“待负责人确认”。
    """
    params = dict(manifest.get("params") or {})
    defaults = dict(manifest.get("param_metadata_defaults") or {})
    overrides = dict(manifest.get("param_metadata") or {})
    contracts: dict[str, dict[str, Any]] = {}
    for name, default in params.items():
        override = dict(overrides.get(name) or {})
        item: dict[str, Any] = {
            "name": name,
            "type": override.get("type") or _parameter_type(default),
            "default": default,
            "editable": bool(override.get("editable", defaults.get("editable", True))),
            "label": str(override.get("label") or name),
            "description": str(
                override.get("description")
                or defaults.get("description")
                or "待负责人确认"
            ),
        }
        # 透传参数边界（仅在有显式定义时）
        for boundary in ("min", "max"):
            if boundary in override:
                item[boundary] = override[boundary]
        contracts[name] = item
    return contracts


def validate_parameter_values(
    contracts: dict[str, dict[str, Any]],
    params: dict[str, Any],
) -> None:
    """Validate parameter values against manifest parameter contracts.

    Raises:
        ValueError: if a submitted parameter is unknown, has the wrong type, or
        falls outside an explicit min/max range.
    """
    unknown_names = sorted(name for name in params if name not in contracts)
    if unknown_names:
        raise ValueError(f"未知参数: {', '.join(unknown_names)}")

    for name, value in params.items():
        contract = contracts.get(name) or {}
        expected_type = str(contract.get("type") or "").lower()
        if value is None or value == "":
            continue

        if expected_type in {"integer", "int"}:
            if isinstance(value, bool):
                raise ValueError(f"参数 {name} 必须是整数")
            if isinstance(value, int):
                numeric = float(value)
            elif isinstance(value, float):
                if not value.is_integer():
                    raise ValueError(f"参数 {name} 必须是整数")
                numeric = float(value)
            elif isinstance(value, str):
                text = value.strip()
                try:
                    parsed = float(text)
                except ValueError as exc:
                    raise ValueError(f"参数 {name} 必须是整数") from exc
                if not parsed.is_integer():
                    raise ValueError(f"参数 {name} 必须是整数")
                numeric = parsed
            else:
                raise ValueError(f"参数 {name} 必须是整数")
        elif expected_type in {"number", "float"}:
            if isinstance(value, bool):
                raise ValueError(f"参数 {name} 必须是数值")
            try:
                numeric = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"参数 {name} 必须是数值") from exc
        elif expected_type in {"boolean", "bool"}:
            if isinstance(value, bool):
                continue
            if isinstance(value, str) and value.strip().lower() in {"true", "false", "1", "0"}:
                continue
            raise ValueError(f"参数 {name} 必须是布尔值")
        elif expected_type == "string":
            if not isinstance(value, str):
                raise ValueError(f"参数 {name} 必须是字符串")
            # String parameters have no numeric bounds.
            continue
        else:
            # Unknown/legacy contract type: only apply numeric bounds below.
            try:
                numeric = float(value)
            except (TypeError, ValueError):
                numeric = None

        has_min = "min" in contract
        has_max = "max" in contract
        if not has_min and not has_max:
            continue
        if numeric is None:
            raise ValueError(f"参数 {name} 必须是数值")
        if has_min and numeric < float(contract["min"]):
            raise ValueError(f"参数 {name} 不能小于 {contract['min']}")
        if has_max and numeric > float(contract["max"]):
            raise ValueError(f"参数 {name} 不能大于 {contract['max']}")
