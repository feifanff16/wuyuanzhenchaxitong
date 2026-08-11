"""诊断成电1 分选算法"进程不退出"的精确根因。

背景：
    成电1 的 lab run 实测显示：算法主体在 ~28 秒内跑完（metrics.json、
    sorting_result.csv 全部写出，准确率 87%），但 Python 子进程在
    module.run(config) 返回后不退出，被 lab.py 的 600s 超时强杀。

    本脚本模拟 lab.py 的子进程启动方式（子进程 + importlib
    加载算法 main.py + stdout 重定向到文件 + CREATE_NEW_PROCESS_GROUP），
    在脚本里插入退出钩子（atexit / __del__ / os._exit 对比）来精确定位
    进程卡在哪个清理阶段。

用法：
    cd backend && python scripts/diagnose_chengdian1_hang.py <input_csv> [--timeout 120]

输出：
    直接打印到控制台（不重定向），观察每个阶段的时间戳。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

# 复用 lab.py 的跨平台进程组创建
BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))
from app.utils.platform_process import create_subprocess_group_kwargs  # noqa: E402
from app.utils.safe_subprocess import popen_checked  # noqa: E402
from _safe_cli import bounded_cli_args, option, positional


# 这是 lab.py:465-474 的子进程脚本，但每个关键步骤前后都加 print + flush，
# 并在 atexit、sys.excepthook、threading 上插桩。
DIAG_SCRIPT_TEMPLATE = r'''
import importlib.util, json, pathlib, sys, os, time, threading, atexit

def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)

log("=== 子进程启动 ===")
log(f"pid={os.getpid()} ppid={os.getppid()}")
log(f"LOKY_MAX_CPU_COUNT={os.environ.get('LOKY_MAX_CPU_COUNT')}")
log(f"OMP_NUM_THREADS={os.environ.get('OMP_NUM_THREADS')}")

# 记录活跃线程
def dump_threads(label):
    threads = threading.enumerate()
    log(f"[{label}] 活跃线程 {len(threads)}: {[t.name for t in threads]}")

dump_threads("import前")

# 退出阶段插桩
def atexit_handler():
    log("=== atexit handler 开始 ===")
    dump_threads("atexit")
    log("=== atexit handler 结束 ===")

atexit.register(atexit_handler)

original_excepthook = sys.excepthook
def traced_excepthook(exc_type, exc_value, tb):
    log(f"=== 未捕获异常: {exc_type.__name__}: {exc_value} ===")
    original_excepthook(exc_type, exc_value, tb)
sys.excepthook = traced_excepthook

entry = pathlib.Path(__ENTRY_PATH__)
config = json.loads(__CONFIG_JSON__)
log(f"加载算法: {entry}")

spec = importlib.util.spec_from_file_location('lab_algorithm', entry)
module = importlib.util.module_from_spec(spec)
sys.path.insert(0, str(entry.parent))
log("开始 exec_module...")
t0 = time.time()
spec.loader.exec_module(module)
log(f"exec_module 完成，耗时 {time.time()-t0:.2f}s")
dump_threads("import后")

log("开始调用 module.run(config)...")
t0 = time.time()
result = module.run(config)
log(f"module.run 返回，耗时 {time.time()-t0:.2f}s")
dump_threads("run返回后")

result_path = pathlib.Path(__RESULT_PATH__)
result_path.write_text(json.dumps(result or {{}}, ensure_ascii=False), encoding='utf-8')
log(f"result.json 已写出: {result_path}")

log("=== 准备退出（进入 Python 清理阶段）===")
log("下一行 log 如果能看到，说明进程正常退出了 Python 清理；")
log("如果看不到，说明卡在 Python 退出清理（atexit/gc/线程池关闭）。")
'''


def build_config(input_csv: Path, output_dir: Path, params: dict) -> dict:
    """模拟 lab.py create_lab_run 的 config 构建。"""
    return {
        "task_id": None,
        "run_id": "DIAG",
        "lab_run": True,
        "input_file": str(input_csv),
        "output_dir": str(output_dir),
        "params": params,
        "algorithm": {
            "algorithm_id": "chengdian1_sorting_v1",
            "entry": "main.py",
        },
    }


def main() -> int:
    cli_args = bounded_cli_args()
    inputs = positional(cli_args)
    if not inputs:
        raise ValueError("missing input_csv")
    args = type("Args", (), {})()
    args.input_csv = Path(inputs[0])
    args.timeout = option(cli_args, "--timeout", 120, int)
    args.output_dir = option(cli_args, "--output-dir", None, Path)

    input_csv = args.input_csv.resolve()
    if not input_csv.is_file():
        print(f"输入文件不存在: {input_csv}", file=sys.stderr)
        return 2

    output_dir = (args.output_dir or Path(f"diagnose_chengdian1_{int(time.time())}")).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    # 模拟 lab.py 的 manifest 默认参数
    params = {
        "pri_min": 0, "pri_max": 1000, "theta": 0.2,
        "block_combine_num": 2, "con_num": 3, "pulse_num_thr": 50,
        "space": 2000, "jit_num": 30, "confidence": 0.85,
    }

    config = build_config(input_csv, output_dir, params)
    config_json = json.dumps(config, ensure_ascii=False)

    plugin_dir = (BACKEND_DIR.parent / "algorithms" / "chengdian1_sorting").resolve()
    entry = plugin_dir / "main.py"
    result_path = output_dir / "result.json"

    # 直接字符串替换（避免 .format 撞到子进程脚本里的 {} 和 {time.strftime}）
    script = (
        DIAG_SCRIPT_TEMPLATE
        .replace("__ENTRY_PATH__", repr(str(entry)))
        .replace("__CONFIG_JSON__", repr(config_json))
        .replace("__RESULT_PATH__", repr(str(result_path)))
    )

    print(f"=== 诊断脚本 ===")
    print(f"输入: {input_csv}")
    print(f"输出目录: {output_dir}")
    print(f"算法入口: {entry}")
    print(f"超时: {args.timeout}s")
    print(f"子进程 stdout 直接打印到本控制台（不重定向），便于观察退出阶段")
    print(f"{'='*60}\n")

    t_start = time.time()
    log_path = output_dir / "log.txt"
    log_handle = log_path.open("w", encoding="utf-8")
    proc = popen_checked(
        [sys.executable, "-B", "-c", script],
        cwd=str(output_dir),
        stdout=log_handle,  # 完全复刻 lab.py 的文件重定向
        stderr=subprocess.STDOUT,
        text=True,
        **create_subprocess_group_kwargs(),
    )

    timed_out = False
    try:
        # 完全复刻 lab.py 的轮询逻辑：只 poll，不读 stdout
        import time as _time
        while True:
            if proc.poll() is not None:
                break
            if time.time() - t_start > args.timeout:
                timed_out = True
                break
            _time.sleep(0.2)
    finally:
        log_handle.close()
        elapsed = time.time() - t_start
        print(f"\n{'='*60}")
        print(f"[父进程] 子进程结束。总耗时 {elapsed:.1f}s，returncode={proc.returncode}")
        print(f"[父进程] log.txt 大小: {log_path.stat().st_size} bytes")
        print(f"[父进程] log.txt 内容（前 500 字节）:")
        try:
            print(log_path.read_text(encoding="utf-8")[:500])
        except Exception as e:
            print(f"  读取失败: {e}")
        print(f"[父进程] result.json 存在: {result_path.exists()}")
        if result_path.exists():
            print(f"[父进程] result.json 内容: {result_path.read_text(encoding='utf-8')[:200]}")
        print(f"[父进程] 输出目录文件:")
        for f in sorted(output_dir.iterdir()):
            print(f"  {f.name}  ({f.stat().st_size} bytes)")

        if timed_out:
            print(f"\n[父进程] ⚠️ 复现成功！子进程在 {args.timeout}s 内未退出。强制终止...")
            from app.utils.platform_process import terminate_subprocess_group
            terminate_subprocess_group(proc.pid)

    if timed_out:
        print(f"\n[结论] 复现成功。进程在 {args.timeout}s 内未退出。")
        print(f"[下一步] 查看 sub_run.json (本次诊断写入的运行元数据)")
        return 1
    else:
        print(f"\n[结论] 进程正常退出。本次未复现 bug（可能需要更大数据量或特定 sklearn 版本）。")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
