"""跨平台子进程管理工具。

Windows 和 Linux（麒麟 V10）的差异：
- 创建独立进程组：
    Linux:   start_new_session=True（= setsid）
    Windows: creationflags=CREATE_NEW_PROCESS_GROUP
- 终止进程组：
    Linux:   进程组信号终止
    Windows: 单进程信号终止 兜底；进程组概念弱，子进程用 taskkill /T 递归终止
- 信号：
    SIGTERM/SIGKILL：Linux 原生；Windows 上 SIGTERM 被 Python 映射为 terminate()，SIGKILL 不存在
- 检查进程存活：
    零信号探测：Linux 抛 ProcessLookupError；Windows 不支持，需用 OpenProcess

本模块统一封装这些差异，调用方只需 create_subprocess_group() / terminate_subprocess_group() / is_process_alive()。
"""

from __future__ import annotations

import os
import platform
import signal
import subprocess
import sys
from pathlib import Path
from typing import Optional

from app.utils.safe_subprocess import run_checked

_IS_WINDOWS = platform.system() == "Windows"


def _valid_pid(pid: int) -> bool:
    return isinstance(pid, int) and 0 < pid < 4_194_304


def _send_signal(pid: int, sig: signal.Signals, *, process_group: bool = False) -> None:
    if not _valid_pid(pid):
        raise ProcessLookupError(pid)
    function_name = "killpg" if process_group else "kill"
    getattr(os, function_name)(pid, sig)


def algorithm_subprocess_env(storage_root: str | Path) -> dict[str, str]:
    """Return a child environment with Matplotlib cache under managed storage."""
    cache_dir = (Path(storage_root) / "cache" / "matplotlib").resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["MPLCONFIGDIR"] = str(cache_dir)
    return env


def create_subprocess_group_kwargs() -> dict:
    """返回 创建独立进程组的 kwargs。

    Linux 用 start_new_session=True，Windows 用 CREATE_NEW_PROCESS_GROUP。
    两边都保证子进程脱离父进程的控制组，便于后续整体终止。
    """
    if _IS_WINDOWS:
        # CREATE_NEW_PROCESS_GROUP: 子进程成为新进程组组头，可被 CTRL_BREAK 信号通知
        CREATE_NEW_PROCESS_GROUP = 0x00000200
        return {"creationflags": CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def is_process_alive(pid: int) -> bool:
    """检查 pid 对应的进程是否还活着。"""
    if pid <= 0:
        return False
    if _IS_WINDOWS:
        # Windows 没有 零信号探测，用 ctypes 调 OpenProcess
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == STILL_ACTIVE
                return False
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            # 退化方案：尝试 tasklist
            try:
                result = run_checked(
                    ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                    capture_output=True, text=True, timeout=3,
                )
                return str(pid) in (result.stdout or "")
            except Exception:
                return False
    else:
        # Linux：零信号探测 不发信号，只检查存在性
        try:
            _send_signal(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True  # 进程存在但没权限发信号
        except OSError:
            return False


def terminate_subprocess_group(pid: int, grace_seconds: float = 3.0) -> None:
    """优雅终止进程组：先 SIGTERM，宽限期内不退出则 SIGKILL。

    Linux：killpg 整组终止（含子进程）
    Windows：taskkill /T /PID 递归终止进程树
    """
    if pid <= 0:
        return

    if _IS_WINDOWS:
        _terminate_windows_process_tree(pid, grace_seconds)
    else:
        _terminate_unix_process_group(pid, grace_seconds)


def _terminate_unix_process_group(pid: int, grace_seconds: float) -> None:
    """Linux/麒麟：killpg 终止进程组。"""
    try:
        _send_signal(pid, signal.SIGTERM, process_group=True)
    except ProcessLookupError:
        return
    except Exception:
        try:
            _send_signal(pid, signal.SIGTERM)
        except (ProcessLookupError, OSError):
            pass

    # 宽限期等待
    import time
    deadline = time.time() + grace_seconds
    while time.time() < deadline:
        if not is_process_alive(pid):
            return
        time.sleep(0.1)

    # SIGKILL 强制
    try:
        _send_signal(pid, signal.SIGKILL, process_group=True)
    except ProcessLookupError:
        return
    except Exception:
        try:
            _send_signal(pid, signal.SIGKILL)
        except (ProcessLookupError, OSError):
            pass


def _terminate_windows_process_tree(pid: int, grace_seconds: float) -> None:
    """Windows：taskkill /T /PID 递归终止进程树。

    /T = 包含子进程；先 /T 优雅终止，不退则 /F /T 强制。
    """
    import time
    # 优雅终止：taskkill /T /PID xxx（发送 WM_CLOSE）
    try:
        run_checked(
            ["taskkill", "/T", "/PID", str(pid)],
            capture_output=True, timeout=5,
        )
    except Exception:
        pass

    deadline = time.time() + grace_seconds
    while time.time() < deadline:
        if not is_process_alive(pid):
            return
        time.sleep(0.2)

    # 强制终止：taskkill /F /T /PID xxx
    try:
        run_checked(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            capture_output=True, timeout=5,
        )
    except Exception:
        pass
