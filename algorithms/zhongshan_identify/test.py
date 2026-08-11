"""
test.py - 使用训练好的RBi-RNN模型验证分选结果
==============================================

读取 sort_result/PDW_receiver_sorted_result.csv 的分选结果，
对每个分选簇（label≠0）进行模型推理验证，计算识别准确率。

用法:
    python test.py                              # 默认路径
    python test.py --model rbirnn_model.pt --cpu
    python test.py --result sort_result/PDW_receiver_sorted_result.csv
"""

import os
import argparse
import sys
import numpy as np
import torch
from collections import Counter

from model import RBiRNN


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


def _option(args: list[str], name: str, default=None, cast=str):
    if name not in args:
        return default
    idx = args.index(name)
    if idx + 1 >= len(args):
        raise ValueError(f"missing value for {name}")
    return cast(args[idx + 1])


# ================================================================
# 数据加载 (与train.py保持一致)
# ================================================================

def load_pdw_file(filepath):
    """加载PDW文件，自动检测分隔符"""
    with open(filepath) as f:
        first = f.readline()
        delim = '\t' if '\t' in first else ','
    return np.loadtxt(filepath, delimiter=delim, skiprows=1)


# ================================================================
# 量化器 (与train.py保持一致)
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
# 模型加载
# ================================================================

def load_model_and_quantizers(model_path, train_data_dir=None, device='cpu'):
    """???????, ?????????????

    Args:
        model_path: ??checkpoint??
        train_data_dir: (????) ?????????
        device: ????
    """
    checkpoint = torch.load(model_path, map_location=device)
    num_classes = checkpoint['num_classes']

    # ?checkpoint??vocab_size, ???????v????????
    dtoa_vocab_size = checkpoint.get('dtoa_vocab_size', 50001)
    rf_vocab_size = checkpoint.get('rf_vocab_size', 19991)
    pw_vocab_size = checkpoint.get('pw_vocab_size', 1001)

    # ?v????????? (????v????)
    quant_dtoa = Quantizer.from_fixed(vmin=0, vmax=5e-3, step=0.1e-6)
    quant_rf   = Quantizer.from_fixed(vmin=10e6, vmax=20e9, step=1e6)
    quant_pw   = Quantizer.from_fixed(vmin=0, vmax=100e-6, step=0.1e-6)

    # ????????v??
    model = RBiRNN(
        dtoa_vocab_size=dtoa_vocab_size,
        rf_vocab_size=rf_vocab_size,
        pw_vocab_size=pw_vocab_size,
        num_classes=num_classes,
    ).to(device)
    model.load_state_dict(checkpoint['model_state_dict'])
    model.eval()

    return model, quant_dtoa, quant_rf, quant_pw, num_classes


# ================================================================
# 簇预测
# ================================================================

def predict_cluster(model, cluster_data, quant_dtoa, quant_rf, quant_pw,
                    seq_len=512, device='cpu'):
    """对一个簇的脉冲数据进行分段预测。

    Args:
        cluster_data: ndarray, shape(N, 3), 列=[TOA, CF, PW], 已按TOA排序
        seq_len: 每段脉冲数

    Returns:
        segment_preds: list, 每个分段的预测标签
    """
    n = len(cluster_data)
    toa = cluster_data[:, 0]
    cf = cluster_data[:, 1]
    pw = cluster_data[:, 2]

    segment_preds = []

    for start in range(0, n, seq_len):
        end = min(start + seq_len, n)
        actual_len = end - start

        # 提取段内数据
        toa_seg = toa[start:end]
        cf_seg = cf[start:end]
        pw_seg = pw[start:end]

        # DTOA: 第1个为0, 后续为 TOA[i-1] - TOA[i]
        dtoa = np.zeros(seq_len)
        if actual_len > 1:
            dtoa[1:actual_len] = toa_seg[:-1] - toa_seg[1:]

        # 量化 (不足512的部分补0)
        dtoa_q = np.zeros(seq_len, dtype=int)
        rf_q = np.zeros(seq_len, dtype=int)
        pw_q = np.zeros(seq_len, dtype=int)

        dtoa_q[:actual_len] = quant_dtoa.transform(np.abs(dtoa[:actual_len]))
        rf_q[:actual_len] = quant_rf.transform(cf_seg)
        pw_q[:actual_len] = quant_pw.transform(pw_seg)

        # 模型推理
        dtoa_t = torch.from_numpy(dtoa_q).long().unsqueeze(0).to(device)
        rf_t = torch.from_numpy(rf_q).long().unsqueeze(0).to(device)
        pw_t = torch.from_numpy(pw_q).long().unsqueeze(0).to(device)

        with torch.no_grad():
            preds, _ = model.predict(dtoa_t, rf_t, pw_t)
        preds = preds.cpu().numpy()[0]  # (seq_len,)

        # 取有效位置的众数作为该段预测标签
        valid_preds = preds[:actual_len]
        seg_label = Counter(valid_preds.tolist()).most_common(1)[0][0]
        segment_preds.append(seg_label)

    return segment_preds


# ================================================================
# 主流程
# ================================================================

def main():
    cli_args = _bounded_cli_args()
    args = type("Args", (), {})()
    args.model = _option(cli_args, "--model", "rbirnn_model.pt", str)
    args.data_dir = _option(cli_args, "--data-dir", None, str)
    args.result = _option(cli_args, "--result", None, str)
    args.seq_len = _option(cli_args, "--seq-len", 512, int)
    args.cpu = "--cpu" in cli_args

    #device = 'cpu' if args.cpu else ('cuda' if torch.cuda.is_available() else 'cpu')
    device = 'cpu'
    script_dir = os.path.dirname(os.path.abspath(__file__))

    if args.data_dir is None:
        args.data_dir = os.path.join(script_dir, 'train_data')
    if args.result is None:
        args.result = os.path.join(script_dir, 'sort_result',
                                   'PDW_receiver_sorted_result.csv')

    #print("=" * 60)
    #print("RBi-RNN 分选结果验证")
    #print("=" * 60)
    #print(f"设备: {device}")
    #print(f"模型: {args.model}")
    #print(f"结果: {args.result}")

    # ---- 1. 加载模型 ----
    #print("\n[1/4] 加载模型...")
    model, quant_dtoa, quant_rf, quant_pw, num_classes = \
        load_model_and_quantizers(args.model, args.data_dir, device)
    #print(f"  模型加载完成，类别数: {num_classes} (0 ~ {num_classes - 1})")

    # ---- 2. 读取分选结果 ----
    #print("\n[2/4] 读取分选结果...")
    data = np.loadtxt(args.result, delimiter=',', skiprows=1)
    labels = data[:, 6].astype(int)
    cluster_ids = np.unique(labels[labels != 0])
    #print(f"  总脉冲: {len(data)}")
    #print(f"  分选簇数 (label≠0): {len(cluster_ids)}")

    # ---- 3. 逐簇预测 ----
    #print("\n[3/4] 逐簇预测...")
    results = []

    for cid in sorted(cluster_ids):
        idx = labels == cid
        cluster = data[idx]

        # 按TOA排序
        cluster = cluster[cluster[:, 1].argsort()]

        # 真实标签: RadarID众数 - 1
        radar_ids = cluster[:, 0].astype(int)
        rid_counter = Counter(radar_ids)
        true_label = rid_counter.most_common(1)[0][0] - 1

        # 提取模型输入 [TOA, CF, PW]
        feature_data = cluster[:, [1, 3, 4]]
        seg_preds = predict_cluster(model, feature_data,
                                    quant_dtoa, quant_rf, quant_pw,
                                    seq_len=args.seq_len, device=device)

        # 簇预测标签 = 各分段标签的众数
        cluster_pred = Counter(seg_preds).most_common(1)[0][0]

        correct = (cluster_pred == true_label)
        results.append((cid, true_label, cluster_pred, len(cluster), len(seg_preds), correct))

        status = "OK" if correct else "NO"
        #print(f"  簇 {cid:3d}: 真实={true_label:2d}  预测={cluster_pred:2d}  "
#              f"脉冲={len(cluster):6d}  分段={len(seg_preds):3d}  {status}")

    # ---- 4. 统计准确率 ----
    #print("\n[4/4] 统计结果...")
    total_clusters = len(results)
    total_correct = sum(1 for r in results if r[5])
    accuracy = total_correct / total_clusters if total_clusters > 0 else 0

    # 按簇大小分组展示
    print(f"\n{'='*50}")
    print(f"分选识别准确率: {accuracy:.4f}  ({accuracy * 100:.2f}%)")
    print(f"正确簇数: {total_correct} / {total_clusters}")
    print(f"{'='*50}")

    # 详细结果表
    #print(f"\n{'簇ID':>5}  {'真实':>4}  {'预测':>4}  {'脉冲数':>7}  {'分段数':>5}  {'结果'}")
    #print("-" * 40)
    for r in results:
        cid, true_l, pred_l, n_pulse, n_seg, ok = r
        flag = "OK" if ok else "NO"
        print(f"{cid:5d}  {true_l:4d}  {pred_l:4d}  {n_pulse:7d}  {n_seg:5d}  {flag}")

    print(f"\n准确率: {accuracy:.4f} ({accuracy * 100:.2f}%)")

    return accuracy, results


if __name__ == '__main__':
    main()
