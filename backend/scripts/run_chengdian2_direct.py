"""直接调用成电2 分选算法（不经前端、不经 API、不经 lab.py 子进程）。

目的：纯粹测量算法本身的执行时间和正确性，排除所有框架因素。
完全模拟 lab.py 构造的 config，直接 import main.py 调用 run()。

用法：
    cd backend && .venv/Scripts/python.exe scripts/run_chengdian2_direct.py [input_csv] [--timeout 600]

默认输入 dataset/PDW_receiver_1.csv，超时 600 秒。
"""

import json
import sys
import time
import importlib.util
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
PROJECT = BACKEND.parent
ALGO_DIR = PROJECT / "algorithms" / "chengdian2_sorting"
INPUT_DEFAULT = PROJECT / "dataset" / "PDW_receiver_1.csv"
sys.path.insert(0, str(BACKEND))

from app.core.config import settings
from _safe_cli import bounded_cli_args, option, positional


def default_output_dir(timestamp: str) -> Path:
    return Path(settings.STORAGE_ROOT) / "validation" / "chengdian2_direct" / timestamp


def main():
    cli_args = bounded_cli_args()
    inputs = positional(cli_args)
    args = type("Args", (), {})()
    args.input_csv = Path(inputs[0]) if inputs else INPUT_DEFAULT
    args.timeout = option(cli_args, "--timeout", 600, int)
    args.output_dir = option(cli_args, "--output-dir", None, Path)

    input_csv = args.input_csv.resolve()
    if not input_csv.is_file():
        print(f"错误：输入文件不存在 {input_csv}", file=sys.stderr)
        return 2

    output_dir = (args.output_dir or default_output_dir(str(int(time.time())))).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    # 复制输入到 output_dir（模拟 lab.py 的行为）
    input_copy = output_dir / input_csv.name
    print(f"复制输入文件到 {input_copy}")
    input_copy.write_bytes(input_csv.read_bytes())

    # 构造 config（完全模拟 lab.py 的 _run_python_plugin）
    config = {
        "task_id": None,
        "run_id": "DIRECT",
        "lab_run": True,
        "input_file": str(input_copy),
        "output_dir": str(output_dir),
        "storage_root": str(Path(settings.STORAGE_ROOT)),
        "params": {
            "thresholds_CF": 1000.0,
            "thresholds_PW": 0.05,
            "thresholds_DOA": 1.5,
        },
        "algorithm": {
            "algorithm_id": "chengdian2_sorting_v1",
            "algorithm_name": "成电2辐射源分选算法",
            "algorithm_type": "sorting",
            "entry": "main.py",
        },
    }

    print(f"\n{'='*60}")
    print(f"直接运行成电2 分选算法（不经任何框架）")
    print(f"{'='*60}")
    print(f"输入: {input_copy} ({input_copy.stat().st_size/1e6:.1f} MB)")
    print(f"输出目录: {output_dir}")
    print(f"参数: {json.dumps(config['params'], ensure_ascii=False)}")
    print(f"超时阈值（仅报告用）: {args.timeout}s")
    print(f"Python: {sys.executable}")
    print(f"{'='*60}\n")

    # 直接 import main.py 并调用 run（和 lab.py 子进程脚本完全一致）
    print(f"[{time.strftime('%H:%M:%S')}] 加载算法模块 main.py...")
    t_load_start = time.time()
    spec = importlib.util.spec_from_file_location("chengdian2_main", ALGO_DIR / "main.py")
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(ALGO_DIR))
    spec.loader.exec_module(module)
    print(f"[{time.strftime('%H:%M:%S')}] 模块加载完成，耗时 {time.time()-t_load_start:.2f}s\n")

    print(f"[{time.strftime('%H:%M:%S')}] 开始调用 module.run(config)...")
    t_run_start = time.time()
    try:
        result = module.run(config)
        elapsed = time.time() - t_run_start
        print(f"\n[{time.strftime('%H:%M:%S')}] module.run() 返回，耗时 {elapsed:.1f}s")
    except Exception as e:
        elapsed = time.time() - t_run_start
        print(f"\n[{time.strftime('%H:%M:%S')}] module.run() 抛异常（{elapsed:.1f}s）: {e}")
        import traceback
        traceback.print_exc()
        return 1

    # 汇总结果
    print(f"\n{'='*60}")
    print(f"运行结果")
    print(f"{'='*60}")
    print(f"总耗时: {elapsed:.1f}s")
    if elapsed > args.timeout:
        print(f"⚠️  超过超时阈值 {args.timeout}s（但算法本身完成了）")
    else:
        print(f"✅ 在超时阈值 {args.timeout}s 内完成")

    print(f"\nrun() 返回值:")
    print(json.dumps(result, ensure_ascii=False, indent=2))

    # 读 metrics.json
    metrics_path = output_dir / "metrics.json"
    if metrics_path.exists():
        metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
        print(f"\nmetrics.json 关键字段:")
        for key in ["rows", "clusters_found", "frame_time", "frame_count",
                     "requested_frame_time", "frame_time_auto_adjusted",
                     "avg_pulses_per_frame", "sorting_rate", "accuracy", "purity"]:
            if key in metrics:
                print(f"  {key}: {metrics[key]}")

    # 输出文件
    print(f"\n输出目录文件:")
    for f in sorted(output_dir.iterdir()):
        print(f"  {f.name}  ({f.stat().st_size/1e6:.2f} MB)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
