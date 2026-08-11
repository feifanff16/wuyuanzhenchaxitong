"""用旧版 lab.py 的 _run_python_plugin 逻辑复现成电1 卡死。

旧版（HEAD commit）的关键特征：
    - 子进程 stdout/stderr 管道模式
    - 父进程 while True 循环只 poll()，不读管道
    - 进程退出后才 communicate()
    - 超时分支 _terminate_process_group + communicate(timeout=1)

这就是经典的 PIPE 死锁模式。本脚本完全复刻该逻辑，验证成电1 是否卡死。
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))
from app.core.config import settings  # noqa: E402
from app.utils.platform_process import (  # noqa: E402
    create_subprocess_group_kwargs,
    terminate_subprocess_group,
)
from app.utils.safe_subprocess import popen_checked  # noqa: E402
from _safe_cli import bounded_cli_args, option, positional


# 旧版 lab.py 的子进程脚本（用 print 输出 result，而非 write_text）
OLD_SCRIPT_TEMPLATE = '''
import importlib.util, json, pathlib, sys
entry = pathlib.Path(__ENTRY_PATH__)
config = json.loads(__CONFIG_JSON__)
spec = importlib.util.spec_from_file_location('lab_algorithm', entry)
module = importlib.util.module_from_spec(spec)
sys.path.insert(0, str(entry.parent))
spec.loader.exec_module(module)
result = module.run(config)
print(json.dumps(result or {}, ensure_ascii=False))
'''


def main() -> int:
    cli_args = bounded_cli_args()
    inputs = positional(cli_args)
    if not inputs:
        raise ValueError("missing input_csv")
    args = type("Args", (), {})()
    args.input_csv = Path(inputs[0])
    args.timeout = option(cli_args, "--timeout", 90, int)

    input_csv = args.input_csv.resolve()
    output_dir = Path(f"diagnose_old_lab_{int(time.time())}").resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    config = {
        "task_id": None, "run_id": "DIAG_OLD", "lab_run": True,
        "input_file": str(input_csv), "output_dir": str(output_dir),
        "params": {"pri_min": 0, "pri_max": 1000, "theta": 0.2,
                   "block_combine_num": 2, "con_num": 3, "pulse_num_thr": 50,
                   "space": 2000, "jit_num": 30, "confidence": 0.85},
        "algorithm": {"algorithm_id": "chengdian1_sorting_v1", "entry": "main.py"},
    }
    config_json = json.dumps(config, ensure_ascii=False)
    plugin_dir = BACKEND_DIR.parent / "algorithms" / "chengdian1_sorting"
    entry = plugin_dir / "main.py"

    script = (
        OLD_SCRIPT_TEMPLATE
        .replace("__ENTRY_PATH__", repr(str(entry)))
        .replace("__CONFIG_JSON__", repr(config_json))
    )

    print(f"=== 旧版 lab.py 复现实验 ===")
    print(f"输入: {input_csv}")
    print(f"超时: {args.timeout}s")
    print(f"关键: stdout=PIPE, stderr=PIPE, 父进程不读管道\n")

    t_start = time.time()
    process = popen_checked(
        [sys.executable, "-B", "-c", script],
        cwd=str(output_dir),
        stdout=subprocess.PIPE,  # ← 旧版用 PIPE
        stderr=subprocess.PIPE,  # ← 旧版用 PIPE
        text=True,
        **create_subprocess_group_kwargs(),
    )

    stdout = ""
    stderr = ""
    timed_out = False
    try:
        while True:
            if process.poll() is not None:
                print(f"[{time.time()-t_start:.1f}s] 进程退出，调用 communicate()...")
                stdout_part, stderr_part = process.communicate()
                stdout += stdout_part or ""
                stderr += stderr_part or ""
                break
            if time.time() - t_start > args.timeout:
                timed_out = True
                print(f"[{time.time()-t_start:.1f}s] ⚠️ 超时！进程未退出。终止进程树...")
                terminate_subprocess_group(process.pid)
                print(f"[{time.time()-t_start:.1f}s] 调用 communicate(timeout=1)...")
                try:
                    stdout_part, stderr_part = process.communicate(timeout=1)
                    stdout += stdout_part or ""
                    stderr += stderr_part or ""
                except subprocess.TimeoutExpired:
                    print(f"[{time.time()-t_start:.1f}s] communicate 也超时！彻底死锁。")
                break
            time.sleep(0.2)
    finally:
        elapsed = time.time() - t_start
        print(f"\n{'='*60}")
        print(f"总耗时: {elapsed:.1f}s, returncode={process.returncode}")
        print(f"stdout 长度: {len(stdout)} bytes")
        print(f"stderr 长度: {len(stderr)} bytes")
        if stdout:
            print(f"stdout 前 300 字节:\n{stdout[:300]}")
        if stderr:
            print(f"stderr 前 500 字节:\n{stderr[:500]}")
        # 写 log.txt 模拟旧版
        (output_dir / "log.txt").write_text(stdout + "\n" + stderr, encoding="utf-8")

    if timed_out:
        print(f"\n[结论] ✅ 复现成功！旧版 lab.py 的 PIPE 死锁模式导致成电1 卡死。")
        return 1
    else:
        print(f"\n[结论] ❌ 未复现。进程在超时前退出。")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
