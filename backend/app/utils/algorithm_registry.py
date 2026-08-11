"""Algorithm registry loading for the analysis pipeline."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import HTTPException


@dataclass(frozen=True)
class AlgorithmPlugin:
    algorithm_id: str
    algorithm_name: str
    algorithm_type: str
    version: str
    path: Path
    entry: str
    params: dict[str, Any]
    runtime: str
    manifest: dict[str, Any]


class AlgorithmRegistry:
    def __init__(self, algorithms_dir: Path):
        self.algorithms_dir = algorithms_dir
        self.registry_path = algorithms_dir / "algorithm_registry.json"
        self.config = self._load_registry()
        self.plugins = self._discover_plugins()

    def _load_registry(self) -> dict[str, Any]:
        if not self.registry_path.exists():
            return {
                "active_sorting": "sorting_demo_v1",
                "active_recognition": "recognition_demo_v1",
                "params": {},
            }
        with self.registry_path.open("r", encoding="utf-8") as source:
            return json.load(source)

    def _discover_plugins(self) -> dict[str, AlgorithmPlugin]:
        plugins: dict[str, AlgorithmPlugin] = {}
        params_by_id = self.config.get("params", {})
        for manifest_path in self.algorithms_dir.glob("*/manifest.json"):
            plugin_dir = manifest_path.parent
            with manifest_path.open("r", encoding="utf-8") as source:
                manifest = json.load(source)

            if manifest.get("enabled") is False:
                continue

            algorithm_id = manifest.get("algorithm_id")
            algorithm_type = manifest.get("algorithm_type")
            if not algorithm_id or algorithm_type not in {"clean", "sorting", "recognition"}:
                continue

            plugins[algorithm_id] = AlgorithmPlugin(
                algorithm_id=algorithm_id,
                algorithm_name=manifest.get("algorithm_name", algorithm_id),
                algorithm_type=algorithm_type,
                version=manifest.get("version", "unknown"),
                path=plugin_dir,
                entry=manifest.get("entry", "main.py"),
                params=dict(params_by_id.get(algorithm_id, {})),
                runtime=manifest.get("runtime", "python"),
                manifest=manifest,
            )
        return plugins

    def active_id(self, algorithm_type: str) -> str | None:
        if algorithm_type == "sorting":
            return self.config.get("active_sorting")
        if algorithm_type == "recognition":
            return self.config.get("active_recognition")
        if algorithm_type == "clean":
            return self.config.get("active_clean")
        return None

    def resolve(self, algorithm_type: str, requested_id: str | None = None) -> AlgorithmPlugin:
        algorithm_id = requested_id or self.active_id(algorithm_type)
        if not algorithm_id:
            raise HTTPException(400, f"No active {algorithm_type} algorithm configured")

        plugin = self.plugins.get(algorithm_id)
        if not plugin:
            available = ", ".join(sorted(self.plugins)) or "none"
            raise HTTPException(404, f"Algorithm {algorithm_id!r} not found or disabled. Available: {available}")
        if plugin.algorithm_type != algorithm_type:
            raise HTTPException(400, f"Algorithm {algorithm_id!r} is {plugin.algorithm_type}, not {algorithm_type}")
        return plugin
