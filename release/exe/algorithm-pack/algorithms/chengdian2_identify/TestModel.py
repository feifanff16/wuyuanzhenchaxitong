import os
import numpy as np
import pandas as pd
import torch
import torch.nn as nn
import torch.nn.functional as F
from pathlib import Path


# ==================== SortNet 模型定义 ====================
class SortNet(nn.Module):
    def __init__(self, d_in=256, in_channels=3, dilation=2, class_num=51):
        super(SortNet, self).__init__()
        self.d_in = d_in
        self.in_channels = in_channels

        # 空洞卷积
        self.dilationconv1 = nn.Conv1d(
            in_channels=in_channels, out_channels=in_channels,
            kernel_size=3, stride=1, dilation=1 * dilation, padding=1 * dilation
        )
        self.attention1 = nn.Linear(in_features=d_in, out_features=d_in)

        self.dilationconv2 = nn.Conv1d(
            in_channels=in_channels, out_channels=in_channels,
            kernel_size=3, stride=1, dilation=2 * dilation, padding=2 * dilation
        )
        self.attention2 = nn.Linear(in_features=d_in, out_features=d_in)

        self.dilationconv3 = nn.Conv1d(
            in_channels=in_channels, out_channels=in_channels,
            kernel_size=3, stride=1, dilation=4 * dilation, padding=4 * dilation
        )
        self.attention3 = nn.Linear(in_features=d_in, out_features=d_in)

        self.dilationconv4 = nn.Conv1d(
            in_channels=in_channels, out_channels=in_channels,
            kernel_size=3, stride=1, dilation=8 * dilation, padding=8 * dilation
        )
        self.attention4 = nn.Linear(in_features=d_in, out_features=d_in)

        self.sigmoid = nn.Sigmoid()
        self.relu = nn.ReLU()

        # CNN
        self.cnnconv1 = nn.Conv1d(
            in_channels=in_channels, out_channels=2 * in_channels,
            kernel_size=3, stride=1, padding=1
        )
        self.maxpool1 = nn.MaxPool1d(kernel_size=3, stride=1, padding=1)

        self.cnnconv2 = nn.Conv1d(
            in_channels=2 * in_channels, out_channels=4 * in_channels,
            kernel_size=3, stride=1, padding=1
        )
        self.maxpool2 = nn.MaxPool1d(kernel_size=3, stride=1, padding=1)

        # 分类
        self.classfier = nn.Linear(
            in_features=d_in * 4 * in_channels,
            out_features=class_num
        )

    def forward(self, x):
        # x: [B, 3, 256]

        # 空洞卷积 + 注意力
        out1 = self.relu(self.dilationconv1(x))              # [B, C, 256]
        out1 = out1 * self.sigmoid(self.attention1(out1))   # Linear作用在最后一维

        out2 = self.relu(self.dilationconv2(x))
        out2 = out2 * self.sigmoid(self.attention2(out2))

        out3 = self.relu(self.dilationconv3(x))
        out3 = out3 * self.sigmoid(self.attention3(out3))

        out4 = self.relu(self.dilationconv4(x))
        out4 = out4 * self.sigmoid(self.attention4(out4))

        out = out1 + out2 + out3 + out4                     # [B, C, 256]

        # CNN
        out = self.maxpool1(self.relu(self.cnnconv1(out)))  # [B, 2C, 256]
        out = self.maxpool2(self.relu(self.cnnconv2(out)))  # [B, 4C, 256]

        # 展平
        out = out.flatten(1)                                # [B, 4C*256]

        # 分类输出
        out = self.classfier(out)                           # [B, class_num]

        return out


# ==================== read_file 函数 ====================
def read_file(file_path):
    """
    读取文件并返回 DataFrame
    支持 .csv 和 .xlsx 文件
    """
    file_extension = os.path.splitext(file_path)[1].lower()

    if file_extension == '.csv':
        df = pd.read_csv(file_path, sep=',')
    elif file_extension == '.xlsx':
        df = pd.read_excel(file_path)
    else:
        raise ValueError("不支持的文件格式，仅支持 .csv 和 .xlsx 文件")

    return df

device = torch.device("cpu")

# 0~7 标签映射
label_name_map = {
    0: 'DZKD-地基1',
    1: 'DZKD-地基2',
    2: 'DZKD-地基3',
    3: 'DZKD-舰载1',
    4: 'DZKD-舰载2',
    5: 'DZKD-舰载3',
    6: 'DZKD-舰载4',
    7: 'DZKD-舰载5',
    8: 'DZKD-舰载6',
    9: 'DZKD-机载1',
    10: 'DZKD-机载2',
    11: 'DZKD-机载3',
    12: 'DZKD-机载4',
    13: 'DZKD-机载5',
    14: 'DZKD-机载6',
    15: 'DZKD-机载7',
    16: 'DZKD-地基4',
    17: 'DZKD-地基5',
    18: 'DZKD-地基6',
}


def build_infer_windows_from_group(
    group_df,
    feature_cols=('DOA', 'RF', 'PW'),
    sort_col='TOA',
    window_size=128,
    step=1,
    pad_short=True,
    pad_mode='repeat_last',
    mean=None,
    std=None
):
    group_df = group_df.sort_values(sort_col).reset_index(drop=True)
    data = group_df.loc[:, feature_cols].to_numpy(dtype=np.float32)
    raw_len = len(data)

    if raw_len == 0:
        return None, 0
    # 如果训练时做过标准化，这里要用训练集的 mean/std
    if mean is not None and std is not None:
        data = (data - mean) / (std + 1e-8)
    # 不足256时补齐
    if raw_len < window_size:
        if not pad_short:
            return None, raw_len

        pad_len = window_size - raw_len
        if pad_mode == 'repeat_last':
            pad_block = np.repeat(data[-1:, :], pad_len, axis=0)
        elif pad_mode == 'zero':
            pad_block = np.zeros((pad_len, data.shape[1]), dtype=np.float32)
        else:
            raise ValueError("pad_mode 只能是 'repeat_last' 或 'zero'")

        data = np.concatenate([data, pad_block], axis=0)

    windows = []
    L = len(data)
    for start in range(0, L - window_size + 1, step):
        win = data[start:start + window_size]   # [256, 3]
        windows.append(win)

    windows = np.stack(windows).astype(np.float32)   # [N, 256, 3]
    windows = np.transpose(windows, (0, 2, 1))       # [N, 3, 256]

    return windows, raw_len


@torch.no_grad()
def infer_one_group(
    model,
    group_df,
    device,
    feature_cols=('DOA', 'RF', 'PW'),
    sort_col='TOA',
    window_size=128,
    step=1,
    pad_short=True,
    pad_mode='repeat_last',
    mean=None,
    std=None,
    label_ids=None,
    batch_size=256
):
    windows, raw_len = build_infer_windows_from_group(
        group_df=group_df,
        feature_cols=feature_cols,
        sort_col=sort_col,
        window_size=window_size,
        step=step,
        pad_short=pad_short,
        pad_mode=pad_mode,
        mean=mean,
        std=std
    )

    if windows is None:
        return {
            'pred_idx': None,
            'radar_id': None,
            'type': None,
            'confidence': None,
            'n_rows': raw_len,
            'n_windows': 0
        }

    x = torch.tensor(windows, dtype=torch.float32).to(device)   # [N, 3, 256]

    model.eval()

    prob_list = []

    for i in range(0, x.size(0), batch_size):
        xb = x[i:i + batch_size]
        logits = model(xb)                # [B, 8]
        probs = F.softmax(logits, dim=1)  # [B, 8]
        prob_list.append(probs.cpu().numpy())

    all_probs = np.concatenate(prob_list, axis=0)  # [N, 8]

    # 同一堆多个窗口，取平均概率
    mean_prob = all_probs.mean(axis=0)
    pred_idx = int(np.argmax(mean_prob))
    confidence = float(mean_prob[pred_idx])
    if label_ids is None:
        raise ValueError('label_ids is required for auditable RadarID mapping')
    radar_id = int(label_ids[pred_idx])
    pred_name = label_name_map[radar_id - 1]

    return {
        'pred_idx': pred_idx,
        'radar_id': radar_id,
        'type': pred_name,
        'confidence': confidence,
        'n_rows': raw_len,
        'n_windows': all_probs.shape[0]
    }


def infer_dataframe_by_last_column(
    df,
    model,
    device,
    group_col=None,
    feature_cols=('DOA', 'RF', 'PW'),
    sort_col='TOA',
    window_size=256,
    step=1,
    pad_short=True,
    pad_mode='repeat_last',
    mean=None,
    std=None,
    label_ids=None,
    batch_size=256
):
    if group_col is None:
        group_col = df.columns[-1]   # 默认最后一列分堆

    group_results = []
    row_result_df = df.copy()

    row_result_df['pred_idx'] = None
    row_result_df['radar_id'] = None
    row_result_df['type'] = None
    row_result_df['confidence'] = np.nan

    for group_id, group in df.groupby(group_col):
        # 主分选标签 0 表示未分配脉冲/噪声，不送入辐射源分类模型。
        if pd.isna(group_id) or group_id == 0:
            group_results.append({
                'group_id': group_id,
                'pred_idx': None,
                'radar_id': None,
                'type': None,
                'confidence': None,
                'n_rows': len(group),
                'n_windows': 0
            })
            continue

        result = infer_one_group(
            model=model,
            group_df=group,
            device=device,
            feature_cols=feature_cols,
            sort_col=sort_col,
            window_size=window_size,
            step=step,
            pad_short=pad_short,
            pad_mode=pad_mode,
            mean=mean,
            std=std,
            label_ids=label_ids,
            batch_size=batch_size
        )

        group_results.append({
            'group_id': group_id,
            'pred_idx': result['pred_idx'],
            'radar_id': result['radar_id'],
            'type': result['type'],
            'confidence': result['confidence'],
            'n_rows': result['n_rows'],
            'n_windows': result['n_windows']
        })

        row_result_df.loc[group.index, 'pred_idx'] = result['pred_idx']
        row_result_df.loc[group.index, 'radar_id'] = result['radar_id']
        row_result_df.loc[group.index, 'type'] = result['type']
        row_result_df.loc[group.index, 'confidence'] = result['confidence']

    group_result_df = pd.DataFrame(group_results)
    return group_result_df, row_result_df


def build_detection_list(group_result_df):
    valid_results = group_result_df.dropna(subset=['type']).copy()
    if valid_results.empty:
        return pd.DataFrame(
            columns=['type', 'group_count', 'row_count', 'row_ratio', 'mean_confidence']
        )

    detection_list = (
        valid_results.groupby('type', as_index=False)
        .agg(
            group_count=('group_id', 'nunique'),
            row_count=('n_rows', 'sum'),
            mean_confidence=('confidence', 'mean'),
        )
    )
    detection_list['row_ratio'] = (
        detection_list['row_count'] / detection_list['row_count'].sum()
    )
    return detection_list.sort_values(
        ['row_count', 'mean_confidence'], ascending=[False, False]
    ).reset_index(drop=True)


if __name__ == "__main__":
    base_dir = Path(__file__).resolve().parent
    model_path = base_dir / "best_model4.pth"
    metadata_path = base_dir / "best_model4_meta.npz"
    input_path = base_dir / "PDW_receiver_labeled.csv"
    metadata = np.load(metadata_path)
    mean = metadata['mean']
    std = metadata['std']
    label_ids = metadata['label_ids'].astype(int)

    model = SortNet(d_in=128, in_channels=3, dilation=2, class_num=len(label_ids))
    model.load_state_dict(torch.load(model_path, map_location=device))
    model = model.to(device).float()
    model.eval()

    # 待推理数据
    df_infer = read_file(input_path)

    # 推理
    group_result_df, row_result_df = infer_dataframe_by_last_column(
        df=df_infer,
        model=model,
        device=device,
        group_col=df_infer.columns[-1],   # 按最后一列分堆
        feature_cols=('DOA', 'CF', 'PW'),
        sort_col='TOA',
        window_size=128,
        step=64,
        pad_short=True,
        pad_mode='repeat_last',
        mean=mean,
        std=std,
        label_ids=label_ids,
        batch_size=256
    )

    detection_list = build_detection_list(group_result_df)

    # ==================== 型号有无识别率 ====================
    print("\n========== 型号有无识别率 ==========")

    # 数据中真实存在的型号集合
    true_radar_ids = df_infer['RadarID'].dropna().unique().astype(int)
    true_types = set()
    for rid in true_radar_ids:
        name = label_name_map.get(rid - 1)
        if name:
            true_types.add(name)

    # 模型检出的型号集合
    pred_types = set(group_result_df.dropna(subset=['type'])['type'])

    # 统计
    hit = true_types & pred_types          # 正确检出
    miss = true_types - pred_types         # 漏检
    false_alarm = pred_types - true_types  # 虚警

    print(f"真实型号数: {len(true_types)}")
    print(f"检出型号数: {len(pred_types)}")
    print(f"正确检出: {len(hit)}")
    print(f"漏检: {len(miss)}  {sorted(miss) if miss else ''}")
    print(f"虚警: {len(false_alarm)}  {sorted(false_alarm) if false_alarm else ''}")
    if len(true_types) > 0:
        print(f"召回率(Recall): {len(hit) / len(true_types) * 100:.1f}%")
    if len(pred_types) > 0:
        print(f"精确率(Precision): {len(hit) / len(pred_types) * 100:.1f}%")

    # 生成19个型号有无识别结果 CSV
    presence_rows = []
    for idx, name in label_name_map.items():
        true_has = name in true_types
        pred_has = name in pred_types
        if true_has and pred_has:
            result = '正确检出'
        elif true_has and not pred_has:
            result = '漏检'
        elif not true_has and pred_has:
            result = '虚警'
        else:
            result = '正确排除'
        presence_rows.append({
            '序号': idx + 1,
            '辐射源型号': name,
            '真实有无': '有' if true_has else '无',
            '预测有无': '有' if pred_has else '无',
            '判定结果': result,
        })

    presence_df = pd.DataFrame(presence_rows)
    presence_path = base_dir / "presence_result.csv"
    presence_df.to_csv(presence_path, index=False, encoding="utf-8-sig")
    print(f"\n型号有无识别结果已保存至: {presence_path.name}")
