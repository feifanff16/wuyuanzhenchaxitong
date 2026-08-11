"""端到端验证：直接调用当前 lab.py 的 _execute_lab_run 跑成电1。

模拟真实 lab run 流程（不走 HTTP，但走完整的 _execute_lab_run → _run_python_plugin
→ subprocess → 算法 main.py → result.json → _build_run_response 链路），
确认当前 lab.py 修复了成电1 的 PIPE 死锁。

成功标准：
    1. 状态为 success（不是 failed/timeout）
    2. 总耗时 < 120 秒（算法 ~33s + 开销）
    3. outputs.output_file 存在且非空
    4. metrics 包含 sorting_rate

用法：
    cd backend && .venv/Scripts/python.exe scripts/verify_chengdian1_e2e.py <input_csv>
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.api.lab import _execute_lab_run, _load_manifest  # noqa: E402
from _safe_cli import bounded_cli_args, positional


def main() -> int:
    inputs = positional(bounded_cli_args())
    if not inputs:
        print("用法: verify_chengdian1_e2e.py <input_csv>", file=sys.stderr)
        return 2

    input_csv = Path(inputs[0]).resolve()
    if not input_csv.is_file():
        print(f"输入文件不存在: {input_csv}", file=sys.stderr)
        return 2

    algorithm_id = "chengdian1_sorting_v1"
    plugin_dir, manifest = _load_manifest(algorithm_id)
    print(f"算法: {manifest['algorithm_name']} ({algorithm_id})")
    print(f"插件目录: {plugin_dir}")
    print(f"入口: {manifest.get('entry', 'main.py')}")
    print(f"runtime: {manifest.get('runtime', 'python')}")

    run_id = "VERIFY1"  # 不符合 LAB_ 模式，但 _execute_lab_run 不校验
    run_dir = Path(f"verify_chengdian1_{int(time.time())}").resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    input_path = run_dir / input_csv.name
    print(f"复制输入文件到 {input_path} ...")
    input_path.write_bytes(input_csv.read_bytes())

    params = {
        "pri_min": 0, "pri_max": 1000, "theta": 0.2,
        "block_combine_num": 2, "con_num": 3, "pulse_num_thr": 50,
        "space": 2000, "jit_num": 30, "confidence": 0.85,
    }

    started_at = datetime.now(timezone.utc)
    print(f"\n开始 _execute_lab_run（异步模式由 BackgroundTasks 驱动，这里同步调用）...")
    print(f"超时配置 LAB_ALGORITHM_TIMEOUT_SECONDS 会从 settings 读取")
    print(f"{'='*60}")

    t0 = time.time()
    response = _execute_lab_run(
        run_id=run_id,
        run_dir=run_dir,
        plugin_dir=plugin_dir,
        manifest=manifest,
        input_path=input_path,
        params=params,
        started_at=started_at,
    )
    elapsed = time.time() - t0

    print(f"{'='*60}")
    print(f"总耗时: {elapsed:.1f}s")
    print(f"状态: {response.get('status')}")
    print(f"错误: {response.get('error')}")

    metrics = response.get("metrics", {})
    print(f"\n--- 关键指标 ---")
    print(f"  accuracy / sorting_rate: {metrics.get('accuracy', metrics.get('sorting_rate'))}")
    print(f"  clusters_found: {metrics.get('clusters_found')}")
    print(f"  rows: {metrics.get('rows')}")
    print(f"  has_truth: {metrics.get('has_truth')}")

    outputs = response.get("outputs", {})
    print(f"\n--- 输出文件 ---")
    for k, v in outputs.items():
        if not isinstance(v, str):
            print(f"  {k}: {v}（非路径字段）")
            continue
        p = Path(v)
        exists = p.exists() if p.is_absolute() else False
        size = p.stat().st_size if exists else 0
        print(f"  {k}: {v} (exists={exists}, {size} bytes)")

    # 验收标准
    print(f"\n{'='*60}")
    print(f"--- 验收 ---")
    checks = [
        ("状态为 success", response.get("status") == "success"),
        ("耗时 < 120s（无死锁）", elapsed < 120),
        ("output_file 存在", outputs.get("output_file") and Path(outputs["output_file"]).exists()),
        ("metrics 含 accuracy", "accuracy" in metrics or "sorting_rate" in metrics),
    ]
    all_pass = True
    for label, ok in checks:
        print(f"  [{'✓' if ok else '✗'}] {label}")
        if not ok:
            all_pass = False

    print(f"\n[结论] {'✅ 验证通过：成电1 在当前 lab.py 下正常运行' if all_pass else '❌ 验证失败'}")

    # 清理（保留 run_dir 供检查，只提示）
    print(f"\n输出目录保留在: {run_dir}")

    return 0 if all_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
