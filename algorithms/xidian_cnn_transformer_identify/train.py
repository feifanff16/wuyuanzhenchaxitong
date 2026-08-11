"""CNN-Transformer 雷达型号识别模型训练脚本。

用 dataset/PDW_receiver_1.csv 训练，按 RadarID 滑窗切样产生训练样本，
训练完保存到 radar_cnn_transformer.pth，供 main.py 推理加载。

用法：
    cd algorithms/xidian_cnn_transformer_identify
    python train.py                    # 默认用 ../../../dataset/PDW_receiver_1.csv
    python train.py /path/to/data.csv  # 指定数据文件
    python train.py --epochs 50        # 自定义 epoch 数

训练数据格式（PDW_receiver_1.csv）：
    RadarID,TOA,DOA,CF,PW,PA,dakd ID
    4,0.000014688,34.5,13735.366,1.395212266,-131.987756,DZKD-舰载1
    标签来源：RadarID（数字）→ dakd ID（型号名，如 DZKD-舰载1）

采样方式：滑窗切样（窗口 128 脉冲，步长 64，50% 重叠）
    每个 RadarID 的脉冲按 TOA 排序后滑窗，每个窗口 = 1 个训练样本
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import random
import sys
import time
from pathlib import Path
from typing import List, Tuple

# 重配置 stdout 为行缓冲，确保后台运行时日志实时刷出（不被块缓冲堆积）
try:
    sys.stdout.reconfigure(line_buffering=True)
    sys.stderr.reconfigure(line_buffering=True)
except Exception:
    pass

import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import DataLoader, Subset
from sklearn.model_selection import train_test_split

# ── 加载原算法模块（含模型定义、特征构建、保存函数）──────────────
PLUGIN_DIR = Path(__file__).resolve().parent
SRC = PLUGIN_DIR / "cnn_transformer_radar_model-1.py"
spec = importlib.util.spec_from_file_location("cnn_transformer_model", SRC)
orig = importlib.util.module_from_spec(spec)
# 必须先注册到 sys.modules，否则模块内的 @dataclass 装饰器会因
# sys.modules.get(cls.__module__) 返回 None 而报 AttributeError
sys.modules["cnn_transformer_model"] = orig
sys.path.insert(0, str(PLUGIN_DIR))
spec.loader.exec_module(orig)

# 复用原模块的组件
RadarModelCNNTransformer = orig.RadarModelCNNTransformer
RadarModelConfig = orig.RadarModelConfig
RadarSequenceDataset = orig.RadarSequenceDataset
_build_feature_matrix = orig._build_feature_matrix
radar_model_loss = orig.radar_model_loss
save_checkpoint = orig.save_checkpoint

# 默认训练数据路径（PLUGIN_DIR = algorithms/xidian_cnn_transformer_identify/）
# parents[0]=algorithms/, parents[1]=项目根
DEFAULT_DATA = PLUGIN_DIR.parents[1] / "dataset" / "PDW_receiver_1.csv"
MODEL_OUTPUT = PLUGIN_DIR / "radar_cnn_transformer.pth"

# 训练超参数
MAX_SEQ_LEN = 128
WINDOW = 128        # 滑窗窗口大小
STRIDE = 32         # 滑窗步长（75% 重叠，提高少数类采样密度）
EPOCHS = 30
BATCH_SIZE = 32
LR = 1e-3
VAL_RATIO = 0.2     # 验证集比例
RANDOM_STATE = 42


def load_pdw_rows(csv_path: Path) -> List[dict]:
    """读取 PDW CSV（兼容 utf-8-sig / gbk）。"""
    for encoding in ("utf-8-sig", "gbk", "latin1"):
        try:
            with csv_path.open("r", encoding=encoding, newline="") as f:
                return list(csv.DictReader(f))
        except UnicodeDecodeError:
            continue
    raise RuntimeError(f"无法解码文件: {csv_path}")


def find_columns(header: List[str]) -> Tuple[str, str, str, str, str, str]:
    """从表头定位 RadarID/TOA/CF/DOA/PW/PA 列（兼容各种命名）。"""
    def find(candidates: List[str]) -> str:
        lower = {h.lower().strip(): h for h in header}
        for c in candidates:
            if c.lower() in lower:
                return lower[c.lower()]
        raise ValueError(f"找不到列，候选: {candidates}，实际表头: {header}")

    id_col = find(["RadarID", "radar_id", "emitter_id", "EmitterID", "ID"])
    toa_col = find(["TOA", "toa", "toa_s", "toa_us"])
    cf_col = find(["CF", "cf", "RF", "rf", "rf_MHz"])
    doa_col = find(["DOA", "doa", "doa_deg"])
    pw_col = find(["PW", "pw", "pw_us"])
    pa_col = find(["PA", "pa", "pa_dBm"])
    return id_col, toa_col, cf_col, doa_col, pw_col, pa_col


def find_name_column(header: List[str]) -> str:
    """找型号名列（dakd ID / dzkd ID 等）。"""
    lower = {h.lower().strip(): h for h in header}
    for c in ["dakd id", "dzkd id", "radar_model", "model", "name"]:
        if c in lower:
            return lower[c]
    return ""  # 找不到返回空，用 radar_id_N 作型号名


def build_sliding_window_samples(
    rows: List[dict],
    id_col: str,
    name_col: str,
    feature_cols: Tuple[str, str, str, str, str],
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, List[str]]:
    """滑窗切样：每个 RadarID 按时间滑窗，产生多个训练样本。

    返回: (features[N,L,8], masks[N,L], labels[N], class_names)
    """
    toa_col, cf_col, doa_col, pw_col, pa_col = feature_cols

    # 按 RadarID 分组
    groups: dict = {}
    for row in rows:
        rid = row.get(id_col, "")
        groups.setdefault(str(rid), []).append(row)

    # 收集型号名映射，按 RadarID 升序定义类别顺序
    radar_ids = sorted(groups.keys(), key=lambda x: (len(x), x))
    # 自然数排序：转 int 排序
    def sort_key(k: str) -> tuple:
        try:
            return (0, int(float(k)))
        except (ValueError, TypeError):
            return (1, k)
    radar_ids.sort(key=sort_key)

    class_names: List[str] = []
    for rid in radar_ids:
        sample_rows = groups[rid]
        if name_col and sample_rows[0].get(name_col):
            class_names.append(str(sample_rows[0][name_col]).strip())
        else:
            class_names.append(f"radar_id_{rid}")
    label_by_rid = {rid: idx for idx, rid in enumerate(radar_ids)}

    feature_list: List[np.ndarray] = []
    mask_list: List[np.ndarray] = []
    label_list: List[int] = []

    print(f"\n{'RadarID':<10}{'型号':<20}{'脉冲数':<10}{'窗口数':<10}")
    print("-" * 55)
    for rid in radar_ids:
        group_rows = groups[rid]
        # 按 TOA 排序
        def toa_val(r):
            try:
                return float(r.get(toa_col, 0) or 0)
            except (TypeError, ValueError):
                return 0.0
        group_rows.sort(key=toa_val)

        n = len(group_rows)
        # 滑窗切样
        if n <= WINDOW:
            starts = [0]  # 不足一个窗口，取整段
        else:
            starts = list(range(0, n - WINDOW + 1, STRIDE))
            if starts[-1] + WINDOW < n:
                starts.append(n - WINDOW)  # 补上最后一段

        for start in starts:
            window_rows = group_rows[start:start + WINDOW]
            # 复用原算法的特征构建（保证训练/推理一致）
            features, mask = _build_feature_matrix(window_rows, MAX_SEQ_LEN)
            feature_list.append(features)
            mask_list.append(mask)
            label_list.append(label_by_rid[rid])

        print(f"{rid:<10}{class_names[label_by_rid[rid]]:<20}{n:<10}{len(starts):<10}")

    features_array = np.stack(feature_list, axis=0)
    masks_array = np.stack(mask_list, axis=0)
    labels_array = np.asarray(label_list, dtype=np.int64)

    print("-" * 55)
    print(f"总计: {len(feature_list)} 个样本，{len(class_names)} 个类别")
    return features_array, masks_array, labels_array, class_names


def compute_class_weights(labels: np.ndarray, num_classes: int) -> torch.Tensor:
    """按样本数倒数计算类别权重，缓解不均衡。"""
    counts = np.bincount(labels, minlength=num_classes).astype(np.float32)
    counts = np.maximum(counts, 1.0)
    weights = counts.sum() / (num_classes * counts)
    return torch.from_numpy(weights).float()


def _bounded_cli_args(max_args: int = 16, max_len: int = 4096) -> list[str]:
    source = list(getattr(sys, "argv", [])[1:])
    if len(source) > max_args:
        raise ValueError("too many command line arguments")
    result = []
    for item in source:
        text = str(item)
        if len(text) > max_len:
            raise ValueError("command line argument is too long")
        result.append(text)
    return result


def _option(args: list[str], name: str, default, cast=str):
    if name not in args:
        return default
    idx = args.index(name)
    if idx + 1 >= len(args):
        raise ValueError(f"missing value for {name}")
    return cast(args[idx + 1])


def main():
    cli_args = _bounded_cli_args()
    positional = [arg for arg in cli_args if not arg.startswith("--")]
    args = type("Args", (), {})()
    args.data = Path(positional[0]) if positional else DEFAULT_DATA
    args.epochs = _option(cli_args, "--epochs", EPOCHS, int)
    args.batch_size = _option(cli_args, "--batch-size", BATCH_SIZE, int)
    args.lr = _option(cli_args, "--lr", LR, float)
    args.output = _option(cli_args, "--output", MODEL_OUTPUT, Path)
    args.device = _option(cli_args, "--device", "auto", str)

    data_path = args.data.resolve()
    if not data_path.is_file():
        print(f"错误：训练数据不存在: {data_path}", file=sys.stderr)
        return 2

    # 设备
    if args.device == "auto":
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    else:
        device = torch.device(args.device)

    print("=" * 60)
    print("CNN-Transformer 雷达型号识别模型训练")
    print("=" * 60)
    print(f"训练数据: {data_path}")
    print(f"设备: {device}")
    print(f"超参数: epochs={args.epochs}, batch_size={args.batch_size}, lr={args.lr}")
    print(f"采样: 窗口 {WINDOW}, 步长 {STRIDE}, 序列长 {MAX_SEQ_LEN}")
    print(f"输出: {args.output}")

    # ── 1. 加载数据并构建样本 ──
    print(f"\n[1/4] 加载数据并滑窗切样...")
    t0 = time.time()
    rows = load_pdw_rows(data_path)
    id_col, toa_col, cf_col, doa_col, pw_col, pa_col = find_columns(list(rows[0].keys()))
    name_col = find_name_column(list(rows[0].keys()))
    print(f"识别列: ID={id_col}, TOA={toa_col}, CF={cf_col}, 型号={name_col or '(无)'}")

    features, masks, labels, class_names = build_sliding_window_samples(
        rows, id_col, name_col, (toa_col, cf_col, doa_col, pw_col, pa_col),
    )
    print(f"数据准备耗时: {time.time()-t0:.1f}s")

    num_classes = len(class_names)
    print(f"\n类别列表 ({num_classes} 个):")
    for i, name in enumerate(class_names):
        cnt = int((labels == i).sum())
        print(f"  [{i:2d}] {name:<20} {cnt} 样本")

    # ── 2. 划分训练/验证集 ──
    print(f"\n[2/4] 划分训练/验证集 ({1-VAL_RATIO:.0%}/{VAL_RATIO:.0%})...")
    dataset = RadarSequenceDataset(features, masks, labels)
    indices = list(range(len(dataset)))
    train_idx, val_idx = train_test_split(
        indices, test_size=VAL_RATIO, random_state=RANDOM_STATE, stratify=labels,
    )
    train_loader = DataLoader(Subset(dataset, train_idx), batch_size=args.batch_size, shuffle=True)
    val_loader = DataLoader(Subset(dataset, val_idx), batch_size=args.batch_size, shuffle=False)
    print(f"训练集: {len(train_idx)} 样本，验证集: {len(val_idx)} 样本")

    # ── 3. 构建模型并训练 ──
    print(f"\n[3/4] 训练模型...")
    cfg = RadarModelConfig(
        input_dim=8, num_classes=num_classes, max_seq_len=MAX_SEQ_LEN,
        cnn_branch_channels=96, cnn_out_dim=256, d_model=256, nhead=8,
        dim_feedforward=768, fusion_dim=384,
    )
    model = RadarModelCNNTransformer(cfg).to(device)
    class_weights = compute_class_weights(labels, num_classes).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=args.epochs)

    param_count = sum(p.numel() for p in model.parameters())
    print(f"模型参数量: {param_count:,}")

    best_val_acc = 0.0
    best_state = None
    patience, bad_epochs = 12, 0

    print(f"\n{'Epoch':<8}{'TrainLoss':<12}{'ValLoss':<12}{'ValAcc':<10}{'LR':<10}{'状态'}")
    print("-" * 60)

    for epoch in range(1, args.epochs + 1):
        # 训练
        model.train()
        train_loss, train_count = 0.0, 0
        for batch_f, batch_m, batch_l in train_loader:
            batch_f, batch_m, batch_l = batch_f.to(device), batch_m.to(device), batch_l.to(device)
            optimizer.zero_grad(set_to_none=True)
            outputs = model(batch_f, batch_m)
            loss = radar_model_loss(outputs["logits"], batch_l, class_weights=class_weights, label_smoothing=0.1)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            train_loss += float(loss.item()) * batch_f.size(0)
            train_count += batch_f.size(0)
        train_loss /= max(1, train_count)

        # 验证
        model.eval()
        val_loss, val_count, val_correct = 0.0, 0, 0
        with torch.no_grad():
            for batch_f, batch_m, batch_l in val_loader:
                batch_f, batch_m, batch_l = batch_f.to(device), batch_m.to(device), batch_l.to(device)
                outputs = model(batch_f, batch_m)
                loss = radar_model_loss(outputs["logits"], batch_l)
                val_loss += float(loss.item()) * batch_f.size(0)
                val_count += batch_f.size(0)
                val_correct += (outputs["predictions"] == batch_l).sum().item()
        val_loss /= max(1, val_count)
        val_acc = val_correct / max(1, val_count)

        current_lr = optimizer.param_groups[0]["lr"]
        scheduler.step()

        # 早停 & 保存最优
        status = ""
        if val_acc > best_val_acc:
            best_val_acc = val_acc
            best_state = {k: v.clone().cpu() for k, v in model.state_dict().items()}
            bad_epochs = 0
            status = "★ 最优"
        else:
            bad_epochs += 1
            status = f"({bad_epochs}/{patience})"
            if bad_epochs >= patience:
                print(f"{epoch:<8}{train_loss:<12.4f}{val_loss:<12.4f}{val_acc:<10.4f}{current_lr:<10.2e}{status} 早停")
                break

        print(f"{epoch:<8}{train_loss:<12.4f}{val_loss:<12.4f}{val_acc:<10.4f}{current_lr:<10.2e}{status}")

    # 恢复最优权重
    if best_state is not None:
        model.load_state_dict(best_state)
        print(f"\n恢复最优模型 (验证准确率 {best_val_acc:.4f})")

    # ── 4. 保存模型 ──
    print(f"\n[4/4] 保存模型到 {args.output}...")
    save_checkpoint(args.output, model, class_names)
    print(f"[OK] 模型已保存: {args.output}")
    print(f"   类别数: {num_classes}")
    print(f"   最佳验证准确率: {best_val_acc:.4f}")
    print(f"\n前端识别页面现在可以调用 xidian_cnn_transformer_identify 算法了。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
