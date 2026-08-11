"""命令行直接运行数据清洗算法，不走前端/lab 端点。

用法：
    # 基本用法
    python scripts/run_clean.py -i ../dataset/mixed_scene_converted.csv

    # 指定参数
    python scripts/run_clean.py -i ../dataset/mixed_scene_converted.csv -c 5 -g 0.0001

    # 指定输出目录
    python scripts/run_clean.py -i input.csv -o /tmp/clean_output -c 3 -g 0

参数说明：
    -i / --input:    输入 CSV 文件路径（必填）
    -o / --output:   输出目录（默认 ./clean_output）
    -c / --cutoff:   outlier_z_cutoff 离群值阈值（默认 9，越小越激进）
    -g / --gap:      structureGapThreshold 时间间隔阈值（默认 0.00055，0=禁用）
"""

import importlib.util
import json
import sys
from pathlib import Path

from _safe_cli import bounded_cli_args, option, required_option


def main():
    cli_args = bounded_cli_args()
    args = type("Args", (), {})()
    args.input = required_option(cli_args, "--input" if "--input" in cli_args else "-i")
    args.output = option(cli_args, "--output" if "--output" in cli_args else "-o", "clean_output")
    args.cutoff = option(cli_args, "--cutoff" if "--cutoff" in cli_args else "-c", 9.0, float)
    args.gap = option(cli_args, "--gap" if "--gap" in cli_args else "-g", 0.00055, float)

    input_path = Path(args.input).resolve()
    output_dir = Path(args.output).resolve()
    if not input_path.exists():
        print(f"❌ 输入文件不存在: {input_path}")
        sys.exit(1)

    # 加载算法插件
    project_root = Path(__file__).resolve().parents[2]
    entry = project_root / "algorithms" / "pdw_cleaning" / "main.py"
    if not entry.exists():
        print(f"❌ 算法入口不存在: {entry}")
        sys.exit(1)

    spec = importlib.util.spec_from_file_location("pdw_cleaning", entry)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    print(f"输入文件: {input_path}")
    print(f"输出目录: {output_dir}")
    print(f"参数: outlier_z_cutoff={args.cutoff}, structureGapThreshold={args.gap}")
    print("-" * 50)

    # 运行
    result = module.run({
        "input_file": str(input_path),
        "output_dir": str(output_dir),
        "params": {
            "outlier_z_cutoff": args.cutoff,
            "structureGapThreshold": args.gap,
        },
    })

    metrics = json.loads((output_dir / "metrics.json").read_text(encoding="utf-8"))

    print(f"总行数:          {metrics['total_rows']:>10,}")
    print(f"清洗后保留:      {metrics['clean_rows']:>10,}")
    print(f"判为噪声:        {metrics['noise_rows']:>10,}")
    print()

    if metrics.get("ground_truth_available"):
        print(f"[有真值标签 is_noise]")
        print(f"  真实噪声总数:    {metrics['total_noise_rows']:>10,}")
        print(f"  真实数据总数:    {metrics['total_real_rows']:>10,}")
        print(f"  正确清洗噪声:    {metrics['cleaned_noise_rows']:>10,}")
        print(f"  正确保留数据:    {metrics['retained_real_rows']:>10,}")
        print(f"  ★ 噪声清洗率:   {metrics['noise_cleaning_rate']*100:>9.1f}%")
        print(f"  ★ 数据保留率:   {metrics['real_data_retention_rate']*100:>9.1f}%")
    else:
        print(f"[无真值标签]")
        print(f"  ★ 噪声占比:     {metrics['noise_cleaning_rate']*100:>9.1f}%")
        print(f"  ★ 数据保留率:   {metrics['real_data_retention_rate']*100:>9.1f}%")

    print()
    print(f"输出文件:")
    print(f"  清洗结果: {output_dir / 'clean_result.csv'}")
    print(f"  噪声数据: {output_dir / 'noise.csv'}")
    print(f"  指标:     {output_dir / 'metrics.json'}")


if __name__ == "__main__":
    main()
