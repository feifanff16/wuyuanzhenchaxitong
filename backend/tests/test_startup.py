from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from app.utils.safe_subprocess import run_checked


BACKEND_ROOT = Path(__file__).resolve().parents[1]


def test_limiter_does_not_read_working_directory_env(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "# 中文配置\nAPP_NAME=无源侦察数据分析系统\n",
        encoding="utf-8",
    )
    code = "from app.utils.limiter import limiter; print(limiter.enabled)"
    result = run_checked(
        [sys.executable, "-X", "utf8=0", "-c", code],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(BACKEND_ROOT)},
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
