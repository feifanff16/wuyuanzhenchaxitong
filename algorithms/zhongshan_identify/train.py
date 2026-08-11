"""
train.py - 基于RBi-RNN的雷达信号分选模型训练
=============================================

数据格式 (train_data/PDW_receiver*.csv):
    RadarID, TOA, DOA, CF(GHz), PW(us), PA
    标签由文件名中的数字决定 (PDW_receiverN.csv → N-1)

预处理:
    CF: GHz → Hz
    PW: us → s
    按512脉冲分段 → 提取DTOA → 三参数量化 → 模型训练

用法:
    python train.py                         # 默认参数训练
    python train.py --epochs 100 --batch 64
    python train.py --lr 5e-4 --save my_model.pt
    python train.py --cpu                   # CPU训练
"""

import os
import re
import glob
import argparse
import sys
import numpy as np

import torch
import torch.nn as nn
from torch.utils.data import Dataset, DataLoader
from tqdm import tqdm

# 导入RBi-RNN模型
from model import RBiRNN, RBiRNNLoss


def _first_int_from_text(text: str) -> int:
    digits: list[str] = []
    for char in text:
        if char.isdigit():
            digits.append(char)
        elif digits:
            break
    if not digits:
        raise ValueError(f"文件名中未找到编号: {text}")
    return int("".join(digits))


def _bounded_cli_args(max_args: int = 32, max_len: int = 4096) -> list[str]:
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


def _option(args: list[str], name: str, default=None, cast=str):
    if name not in args:
        return default
    idx = args.index(name)
    if idx + 1 >= len(args):
        raise ValueError(f"missing value for {name}")
    return cast(args[idx + 1])


# ================================================================
# 数据加载
# ================================================================

def load_pdw_file(filepath):
    """加载单个PDW CSV文件，自动检测分隔符。

    Returns:
        ndarray: [RadarID, TOA, DOA, CF, PW, PA]
    """
    with open(filepath) as f:
        first = f.readline()
        delim = '\t' if '\t' in first else ','
    return np.loadtxt(filepath, delimiter=delim, skiprows=1)


# ================================================================
# 量化器
# ================================================================

class Quantizer:
    """连续值 → 离散索引 (1-based, 0预留为padding)"""

    def __init__(self, num_bins, scale='log', margin_pct=0.5):
        self.num_bins = num_bins
        self.scale = scale
        self.margin_pct = margin_pct
        self.bins_ = None

    def fit(self, values):
        vmin = np.percentile(values, self.margin_pct)
        vmax = np.percentile(values, 100 - self.margin_pct)
        if self.scale == 'log':
            vmin = max(vmin, 1e-12)
            self.bins_ = np.logspace(np.log10(vmin), np.log10(vmax), self.num_bins + 1)
        else:
            self.bins_ = np.linspace(vmin, vmax, self.num_bins + 1)
        return self

    @classmethod
    def from_fixed(cls, vmin, vmax, step):
        """创建固定均匀分箱的量化器。

        Args:
            vmin: 量化范围下界
            vmax: 量化范围上界
            step: 量化步长

        Returns:
            Quantizer: 已初始化分箱边界的量化器
        """
        q = cls(num_bins=0)
        q.scale = 'fixed'
        q.num_bins = int(round((vmax - vmin) / step))
        q.bins_ = np.linspace(vmin, vmax, q.num_bins + 1)
        return q

    def transform(self, values):
        if self.bins_ is None:
            raise RuntimeError("Quantizer not fitted")
        # 钳制到量化范围 [bins_[0], bins_[-1]]
        values = np.clip(values, self.bins_[0], self.bins_[-1])
        indices = np.digitize(values, self.bins_) - 1
        indices = np.clip(indices, 0, self.num_bins - 1)
        return indices + 1  # 1-based

    def vocab_size(self):
        return self.num_bins + 1


# ================================================================
# 数据集
# ================================================================

class PDWSegmentDataset(Dataset):
    """PDW片段数据集。

    从 train_data/PDW_receiver*.csv 读取数据，按512脉冲分段，
    量化 DTOA/RF/PW 为离散索引，标签取自文件名编号。

    Args:
        data_dir: train_data目录路径
        seq_len: 每段脉冲数 (默认512)
        dtoa_bins: DTOA量化bin数
        rf_bins: RF量化bin数
        pw_bins: PW量化bin数
    """

    def __init__(self, data_dir, seq_len=512,
                 dtoa_bins=2000, rf_bins=2000, pw_bins=1000):
        super().__init__()
        self.seq_len = seq_len

        # 扫描所有文件 (匹配 PDW_receiver*.csv 和 PDWnew_receiver*.csv)
        files = sorted(glob.glob(os.path.join(data_dir, 'PDW_receiver*.csv')) +
                       glob.glob(os.path.join(data_dir, 'PDWnew_receiver*.csv')))
        if not files:
            raise FileNotFoundError(f"在 {data_dir} 中未找到 PDW_receiver*.csv 或 PDWnew_receiver*.csv 文件")

        print(f"找到 {len(files)} 个数据文件")
        for f in files:
            fn = os.path.basename(f)
            fid = _first_int_from_text(fn)
            print(f"  {fn} → 标签 {fid-1}")

        # ---- 创建固定均匀量化器 ----
        print("\n[量化器] 创建固定均匀量化器...")
        self.quant_dtoa = Quantizer.from_fixed(vmin=0, vmax=5e-3, step=0.1e-6)
        self.quant_rf   = Quantizer.from_fixed(vmin=10e6, vmax=20e9, step=1e6)
        self.quant_pw   = Quantizer.from_fixed(vmin=0, vmax=100e-6, step=0.1e-6)

        print(f"  量化词表大小 — DTOA: {self.quant_dtoa.vocab_size()}, "
              f"RF: {self.quant_rf.vocab_size()}, PW: {self.quant_pw.vocab_size()}")

        # ---- 按文件分段 ----
        print("\n[分段] 构建样本...")
        self.samples = []
        total_segments = 0
        self.num_classes = 0

        for f in files:
            fn = os.path.basename(f)
            fid = _first_int_from_text(fn)
            label = fid - 1
            self.num_classes = max(self.num_classes, fid)

            data = load_pdw_file(f)
            data[:, 3] *= 1e9
            data[:, 4] *= 1e-6

            n = len(data)
            if n < seq_len:
                print(f"  警告: {fn} 仅有 {n} 个脉冲，不足 {seq_len}，跳过")
                continue

            for start in range(0, n - seq_len + 1, seq_len):
                seg = data[start:start + seq_len]

                # DTOA
                toa_seg = seg[:, 1]
                dtoa = np.zeros(seq_len)
                dtoa[1:] = toa_seg[:-1] - toa_seg[1:]

                self.samples.append({
                    'dtoa': self.quant_dtoa.transform(np.abs(dtoa)),
                    'rf': self.quant_rf.transform(seg[:, 3]),
                    'pw': self.quant_pw.transform(seg[:, 4]),
                    'label': label,
                })
                total_segments += 1

        print(f"\n共生成 {total_segments} 个片段 (每个 {seq_len} 脉冲)")
        print(f"类别数: {self.num_classes} (标签 0 ~ {self.num_classes-1})")

    def __len__(self):
        return len(self.samples)

    def __getitem__(self, idx):
        s = self.samples[idx]
        dtoa = torch.from_numpy(s['dtoa']).long()
        rf = torch.from_numpy(s['rf']).long()
        pw = torch.from_numpy(s['pw']).long()
        label = torch.full((self.seq_len,), s['label'], dtype=torch.long)
        return dtoa, rf, pw, label


# ================================================================
# 训练函数
# ================================================================

def train_model(data_dir, num_epochs=50, batch_size=32, seq_len=512,
                lr=1e-3, embedding_dim=32, hidden_size=128, m=3,
                lambda_recon=1.0, lambda_center=0.5, dropout=0.1,
                device='cuda', save_path=None):
    """训练RBi-RNN模型。

    Args:
        data_dir: train_data目录
        num_epochs: 训练轮数
        batch_size: 批次大小
        seq_len: 序列长度
        lr: 学习率
        embedding_dim: 参数字嵌入维度
        hidden_size: GRU隐状态维度
        m: GRU深度参数
        lambda_recon: 重构损失权重
        lambda_center: Center Loss权重
        dropout: Dropout比例
        device: 训练设备
        save_path: 模型保存路径

    Returns:
        model: 训练好的RBiRNN模型
        dataset: PDWSegmentDataset实例
    """
    device = torch.device(device if torch.cuda.is_available() else 'cpu')
    print(f"\n训练设备: {device}")

    # ---- 数据集 ----
    dataset = PDWSegmentDataset(data_dir, seq_len=seq_len)
    loader = DataLoader(dataset, batch_size=batch_size, shuffle=True, num_workers=0)

    # ---- 模型 ----
    model = RBiRNN(
        dtoa_vocab_size=dataset.quant_dtoa.vocab_size(),
        rf_vocab_size=dataset.quant_rf.vocab_size(),
        pw_vocab_size=dataset.quant_pw.vocab_size(),
        embedding_dim=embedding_dim,
        hidden_size=hidden_size,
        m=m,
        num_classes=dataset.num_classes,
        dropout=dropout,
    ).to(device)

    criterion = RBiRNNLoss(
        num_classes=dataset.num_classes,
        feat_dim=hidden_size,
        lambda_recon=lambda_recon,
        lambda_center=lambda_center,
    ).to(device)

    optimizer = torch.optim.Adam(model.parameters(), lr=lr)
    scheduler = torch.optim.lr_scheduler.StepLR(optimizer, step_size=20, gamma=0.5)

    n_params = sum(p.numel() for p in model.parameters())
    print(f"模型参数量: {n_params:,}")
    print(f"训练配置: epochs={num_epochs}, batch={batch_size}, lr={lr}")
    print("-" * 60)

    # ---- 训练循环 ----
    best_loss = float('inf')

    for epoch in range(1, num_epochs + 1):
        model.train()
        total_loss = 0
        total_ce = 0
        total_recon = 0
        total_center = 0
        n_batches = 0

        pbar = tqdm(loader, desc=f"Epoch {epoch}/{num_epochs}", leave=False)
        for dtoa, rf, pw, labels in pbar:
            dtoa = dtoa.to(device)
            rf = rf.to(device)
            pw = pw.to(device)
            labels = labels.to(device)

            optimizer.zero_grad()

            logits, reconstruction, x_original, features = model(dtoa, rf, pw)
            loss, loss_dict = criterion(logits, reconstruction, x_original,
                                        features, labels)
            loss.backward()
            optimizer.step()

            total_loss += loss.item()
            total_ce += loss_dict['loss_ce']
            total_recon += loss_dict['loss_recon']
            total_center += loss_dict['loss_center']
            n_batches += 1

            pbar.set_postfix({'loss': f"{loss.item():.4f}"})

        scheduler.step()

        avg_loss = total_loss / n_batches
        avg_ce = total_ce / n_batches
        avg_recon = total_recon / n_batches
        avg_center = total_center / n_batches
        current_lr = scheduler.get_last_lr()[0]

        print(f"Epoch {epoch:3d}/{num_epochs} | "
              f"loss={avg_loss:.4f}  ce={avg_ce:.4f}  recon={avg_recon:.4f}  "
              f"center={avg_center:.4f} | lr={current_lr:.2e}")

        # 保存最佳模型
        if save_path and avg_loss < best_loss:
            best_loss = avg_loss
            torch.save({
                'epoch': epoch,
                'model_state_dict': model.state_dict(),
                'optimizer_state_dict': optimizer.state_dict(),
                'loss': avg_loss,
                'num_classes': dataset.num_classes,
                'dtoa_vocab_size': dataset.quant_dtoa.vocab_size(),
                'rf_vocab_size': dataset.quant_rf.vocab_size(),
                'pw_vocab_size': dataset.quant_pw.vocab_size(),
            }, save_path)

    if save_path:
        print(f"\n最佳模型已保存至: {save_path} (loss={best_loss:.4f})")

    return model, dataset


# ================================================================
# 主入口
# ================================================================

if __name__ == '__main__':
    cli_args = _bounded_cli_args()
    args = type("Args", (), {})()
    args.data_dir = _option(cli_args, "--data-dir", None, str)
    args.epochs = _option(cli_args, "--epochs", 50, int)
    args.batch = _option(cli_args, "--batch", 32, int)
    args.seq_len = _option(cli_args, "--seq-len", 512, int)
    args.lr = _option(cli_args, "--lr", 1e-3, float)
    args.embed_dim = _option(cli_args, "--embed-dim", 32, int)
    args.hidden_size = _option(cli_args, "--hidden-size", 128, int)
    args.m = _option(cli_args, "--m", 3, int)
    args.lambda_recon = _option(cli_args, "--lambda-recon", 1.0, float)
    args.lambda_center = _option(cli_args, "--lambda-center", 0.5, float)
    args.dropout = _option(cli_args, "--dropout", 0.1, float)
    args.save = _option(cli_args, "--save", "rbirnn_model.pt", str)
    args.cpu = "--cpu" in cli_args

    # 默认data_dir
    if args.data_dir is None:
        args.data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'train_data')

    device = 'cpu' if args.cpu else 'cuda'

    print("=" * 60)
    print("RBi-RNN 雷达信号分选模型训练")
    print("=" * 60)

    model, dataset = train_model(
        data_dir=args.data_dir,
        num_epochs=args.epochs,
        batch_size=args.batch,
        seq_len=args.seq_len,
        lr=args.lr,
        embedding_dim=args.embed_dim,
        hidden_size=args.hidden_size,
        m=args.m,
        lambda_recon=args.lambda_recon,
        lambda_center=args.lambda_center,
        dropout=args.dropout,
        device=device,
        save_path=args.save,
    )

    print(f"\n训练完成!")
    print(f"最终模型: {args.save}")
