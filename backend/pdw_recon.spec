# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for 无源侦察数据分析系统."""

import os, sys
from pathlib import Path

_BACKEND = Path(SPECPATH).resolve()  # pdw_recon.spec 所在目录 = backend/
_PROJECT = _BACKEND.parent

# 数据目录（相对 backend/）
_DATA_DIRS = [
    ("static", "static"),
]

# 隐藏导入
_HIDDEN_IMPORTS = [
    "app", "app.main",
    "webview", "webview.platforms.cef",
    "uvicorn.logging", "uvicorn.loops",
    "app.api.data", "app.api.lab", "app.api.analysis", "app.api.algorithms",
    "app.api.auth", "app.api.tasks", "app.api.results", "app.api.emitters",
    "app.api.reports", "app.api.admin", "app.api.validation_legacy", "app.api.ws",
    "app.core.config", "app.core.database", "app.core.auth", "app.core.security",
    "app.models.user", "app.models.algorithm", "app.models.result",
    "app.services.sorting_metrics", "app.services.algorithm_params_service",
    "app.utils.storage", "app.utils.platform_process",
    "pandas", "numpy", "scipy", "sklearn",
    "sqlalchemy.sql.default_comparator",
    "passlib.handlers.bcrypt",
]

# 图标路径（如果存在）
_ICON = str(_BACKEND / "icon.ico") if (_BACKEND / "icon.ico").exists() else None

a = Analysis(
    ['run_exe.py'],
    pathex=[str(_BACKEND)],
    binaries=[],
    datas=[(str(_BACKEND / src), dst) for src, dst in _DATA_DIRS if (_BACKEND / src).exists()],
    hiddenimports=_HIDDEN_IMPORTS,
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='pdw_recon',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    runtime_tmpdir=None,
    target_arch=None,
    icon=_ICON,
)
