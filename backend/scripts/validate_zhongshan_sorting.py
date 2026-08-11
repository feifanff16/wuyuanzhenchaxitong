"""验证中山大学分选算法在 add_dataset 上的分选率（todo #15）。

用法（在 backend/ 目录下运行，需已 pip install -r requirements.txt）：
    python scripts/validate_zhongshan_sorting.py

脚本流程：
1. 环境自检（torch/scipy/sklearn/pandas）
2. 把 add_dataset/PDW_receiver补充.csv 转成 UTF-8（中山算法读 utf-8-sig）
3. 用平台 _run_plugin 跑 zhongshan_sorting
4. 用统一指标函数 compute_unified_sorting_metrics 计算多数投票准确率
5. 输出报告：是否达到 96%，并打印每簇的多数投票明细

todo #15 期望：在已知辐射源数据集上，中山分选的分选率应 ≥96%。
若未达标，说明需要联系中山大学算法方调参或检查数据兼容性。
"""

from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

# 允许从 backend/ 或项目根运行
BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings


def default_validation_dir(timestamp: str) -> Path:
    return Path(settings.STORAGE_ROOT) / "validation" / "zhongshan_sorting" / timestamp


def step(msg: str) -> None:
    print(f"\n>>> {msg}")


def check_environment() -> bool:
    """检查运行算法所需依赖。"""
    step("环境自检")
    missing = []
    for mod in ["torch", "numpy", "pandas", "scipy", "sklearn"]:
        try:
            __import__(mod)
            print(f"  [OK] {mod}")
        except ImportError as e:
            print(f"  [MISSING] {mod}: {e}")
            missing.append(mod)
    if missing:
        print(f"\n缺少依赖: {missing}")
        print("请先在 backend/ 下执行: pip install -r requirements.txt")
        return False
    return True


def ensure_utf8_input(src: Path, dst: Path) -> int:
    """把 GB18030 编码的源 CSV 转成 UTF-8（中山算法用 utf-8-sig 读）。"""
    import codecs
    encodings_to_try = ["gb18030", "utf-8-sig", "utf-8"]
    rows: list[list[str]] = []
    header: list[str] = []
    for enc in encodings_to_try:
        try:
            with codecs.open(src, "r", encoding=enc) as f:
                reader = csv.reader(f)
                header = next(reader)
                rows = list(reader)
            print(f"  源文件编码识别为: {enc}")
            break
        except UnicodeDecodeError:
            continue
    if not rows:
        raise RuntimeError(f"无法解码 {src}（尝试过 {encodings_to_try}）")

    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return len(rows)


def run_zhongshan(input_csv: Path, output_dir: Path) -> dict:
    """通过平台 _run_plugin 跑 zhongshan_sorting。"""
    from app.utils.algorithm_registry import AlgorithmRegistry
    from app.api.analysis import _run_plugin

    registry = AlgorithmRegistry(PROJECT_ROOT / "algorithms")
    plugin = registry.resolve("sorting", "zhongshan_sorting_v1")
    output_dir.mkdir(parents=True, exist_ok=True)
    config = {
        "task_id": "VALIDATE_ZHONGSHAN",
        "input_file": str(input_csv),
        "output_dir": str(output_dir),
        "params": dict(plugin.params),
        "algorithm": plugin.manifest,
    }
    print(f"  调用算法: {plugin.algorithm_id} (entry={plugin.entry})")
    print(f"  输入: {input_csv}")
    print(f"  输出目录: {output_dir}")
    result = _run_plugin(plugin, config, "VALIDATE_ZHONGSHAN", timeout_seconds=1800)
    print(f"  算法返回: clusters_found={result.get('clusters_found')}")
    return result


def evaluate(input_csv: Path, output_csv: Path, total_pulses: int) -> dict:
    """用平台统一指标函数计算准确率。"""
    from app.services.sorting_metrics import compute_unified_sorting_metrics
    return compute_unified_sorting_metrics(input_csv, output_csv, total_pulses=total_pulses)


def acceptance_exit_code(metrics: dict) -> int:
    """96% 是唯一通过线；95%-96% 仍须以非零码表示未达承诺。"""
    if not metrics.get("has_truth") or metrics.get("accuracy") is None:
        return 4
    return 0 if float(metrics["accuracy"]) >= 0.96 else 3


def write_reports(run_dir: Path, metrics: dict, output_csv: Path) -> tuple[Path, Path]:
    json_path = run_dir / "metrics.json"
    json_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    accuracy = metrics.get("accuracy")
    accuracy_text = f"{float(accuracy) * 100:.4f}%" if accuracy is not None else "不可计算"
    lines = [
        "# add_dataset 中山分选验收结果",
        "",
        f"- 运行时间：{datetime.now().astimezone().isoformat()}",
        f"- 输出 CSV：`{output_csv}`",
        f"- 总脉冲数：{metrics.get('total_pulses')}",
        f"- 正确脉冲数：{metrics.get('correct_pulses')}",
        f"- accuracy：{accuracy_text}",
        f"- 96% 验收：{'PASS' if acceptance_exit_code(metrics) == 0 else 'FAIL'}",
        "",
        "## 每簇多数投票明细",
        "",
        "| 预测簇 | 多数真值辐射源 ID | 正确数 | 总数 | purity |",
        "|---|---:|---:|---:|---:|",
    ]
    for cluster_id, info in sorted(
        metrics.get("per_cluster_majority", {}).items(),
        key=lambda item: item[1].get("total", 0),
        reverse=True,
    ):
        lines.append(
            f"| {cluster_id} | {info.get('truth_id')} | {info.get('count')} | "
            f"{info.get('total')} | {float(info.get('purity', 0)):.6f} |"
        )
    markdown_path = run_dir / "report.md"
    markdown_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, markdown_path


def main() -> int:
    print("=" * 70)
    print("中山大学分选算法在 add_dataset 上的分选率验证（todo #15）")
    print("=" * 70)

    if not check_environment():
        return 1

    src = PROJECT_ROOT / "add_dataset" / "PDW_receiver补充.csv"
    if not src.exists():
        print(f"\n[FAIL] 数据集不存在: {src}")
        return 1

    run_dir = default_validation_dir(datetime.now().strftime("%Y%m%d_%H%M%S"))
    run_dir.mkdir(parents=True, exist_ok=False)
    try:
        step(f"转换数据集为 UTF-8（源: {src.name}）")
        utf8_input = run_dir / "input_utf8.csv"
        total = ensure_utf8_input(src, utf8_input)
        print(f"  转换完成: {total} 条脉冲")

        step("运行中山大学分选算法（这一步可能需要几分钟）")
        output_dir = run_dir / "output"
        try:
            result = run_zhongshan(utf8_input, output_dir)
        except Exception as e:
            print(f"\n[FAIL] 算法运行失败: {e}")
            print("可能原因：")
            print("  1. 算法依赖未装（torch/scipy/sklearn）")
            print("  2. 算法内部异常（请联系算法方）")
            return 2

        output_csv = Path(result["output_file"])
        if not output_csv.exists():
            print(f"\n[FAIL] 算法未产出输出文件: {output_csv}")
            return 2

        step("计算平台层统一分选准确率")
        metrics = evaluate(utf8_input, output_csv, total_pulses=total)
        metrics_path, report_path = write_reports(run_dir, metrics, output_csv)
        print(f"\n{'='*70}")
        print("验证结果")
        print("=" * 70)
        print(f"  数据集脉冲数:       {metrics['total_pulses']}")
        print(f"  是否含真值:         {metrics['has_truth']}")
        print(f"  真值来源:           {metrics['truth_source']}")
        if metrics["has_truth"]:
            print(f"  真值辐射源数:       {metrics['true_cluster_count']}")
        print(f"  预测簇数:           {metrics['pred_cluster_count']}")
        print(f"  正确脉冲数:         {metrics['correct_pulses']}")
        print(f"  分选准确率 (acc):   {metrics['accuracy']:.4f}  ({metrics['accuracy']*100:.2f}%)")
        print(f"  脉冲利用率:         {metrics['utilization']:.4f}  ({metrics['utilization']*100:.2f}%)")
        print(f"  指标 JSON:          {metrics_path}")
        print(f"  验收报告:           {report_path}")

        print(f"\n  每簇多数投票明细（按脉冲数降序，前 20 个）:")
        sorted_clusters = sorted(
            metrics.get("per_cluster_majority", {}).items(),
            key=lambda kv: kv[1].get("total", 0),
            reverse=True,
        )
        print(f"    {'簇ID':<12} {'判定真值':<10} {'正确/总数':<14} {'purity':<10}")
        for cluster_id, info in sorted_clusters[:20]:
            print(f"    {cluster_id:<12} {info['truth_id']:<10} "
                  f"{info['count']}/{info['total']:<14} {info['purity']:.3f}")

        # 判定
        target = 0.96
        print(f"\n{'='*70}")
        if metrics["has_truth"] and metrics["accuracy"] is not None:
            if metrics["accuracy"] >= target:
                print(f"[PASS] 达标：分选率 {metrics['accuracy']*100:.2f}% >= 96%")
                return 0
            elif metrics["accuracy"] >= 0.95:
                print(f"[FAIL] 接近达标：分选率 {metrics['accuracy']*100:.2f}% >= 95% 但 < 96%")
                print("  建议：联系中山大学算法方微调参数，或检查数据预处理是否合理。")
                return 3
            else:
                print(f"[FAIL] 未达标：分选率 {metrics['accuracy']*100:.2f}% < 95%")
                print("  可能原因：")
                print("    1. 算法参数不适合本数据集（需中山算法方调参）")
                print("    2. 数据预处理（单位/字段映射）有问题")
                print("    3. 算法本身在该数据类型上表现不佳")
                return 3
        else:
            print("[UNKNOWN] 无法评估：数据集没有真值列（RadarID）")
            return 4
    finally:
        print(f"\n运行证据目录: {run_dir}")


if __name__ == "__main__":
    sys.exit(main())
