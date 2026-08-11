# -*- coding: utf-8 -*-
"""
CNN-Transformer 雷达型号识别网络

输入：
    x:    [B, L, D]，簇级 PDW 时序特征
    mask: [B, L]，True 表示有效脉冲，False 表示填充位置

默认特征顺序：
    [DTOA/PRI, CF, DOA, PW, PA, dCF, dPW, dPA]

网络：
    多尺度 1D-CNN -> Transformer -> 特征融合 -> SE 通道注意力
    -> 掩码注意力池化 -> 雷达型号分类头
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple
import csv
import math
import sys

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch import Tensor
from torch.utils.data import DataLoader, Dataset


UNKNOWN_LABEL = "__unknown__"


@dataclass
class RadarModelConfig:
    input_dim: int = 8
    num_classes: int = 12
    max_seq_len: int = 512

    cnn_branch_channels: int = 64
    cnn_out_dim: int = 192
    cnn_kernel_sizes: Tuple[int, ...] = (3, 5, 7)
    cnn_dropout: float = 0.10

    d_model: int = 192
    nhead: int = 6
    num_transformer_layers: int = 4
    dim_feedforward: int = 512
    transformer_dropout: float = 0.10
    norm_first: bool = True
    learnable_position: bool = True

    fusion_dim: int = 256
    se_reduction: int = 8
    classifier_hidden_dim: int = 128
    classifier_dropout: float = 0.20

    def validate(self) -> None:
        if self.input_dim <= 0:
            raise ValueError("input_dim 必须大于 0。")
        if self.num_classes <= 1:
            raise ValueError("num_classes 必须大于 1。")
        if self.d_model % self.nhead != 0:
            raise ValueError("d_model 必须能够被 nhead 整除。")
        if self.max_seq_len <= 0:
            raise ValueError("max_seq_len 必须大于 0。")
        if not self.cnn_kernel_sizes:
            raise ValueError("cnn_kernel_sizes 不能为空。")
        if any(k <= 0 or k % 2 == 0 for k in self.cnn_kernel_sizes):
            raise ValueError("卷积核尺寸必须为正奇数。")


def find_workspace_data_paths(base_dir: Optional[Path] = None) -> Dict[str, Path]:
    """在工作区中自动定位输入数据目录和雷达库文件。"""
    base = Path(base_dir or Path(__file__).resolve().parent).resolve()
    result: Dict[str, Path] = {}

    if (base / "1s 含噪不含噪").exists():
        result["data_dir"] = base / "1s 含噪不含噪"
    if (base / "5s 250w+").exists():
        result["data_dir_5s"] = base / "5s 250w+"

    scene_candidates = [
        (base / "5s 250w+" / "mixed_scene_pdw_13_required_cleaned.csv", "5s"),
        (base / "1s 含噪不含噪" / "mixed_scene_with_noise.csv", "1s_with_noise"),
        (base / "1s 含噪不含噪" / "mixed_scene_without_noise.csv", "1s_without_noise"),
    ]
    for path, label in scene_candidates:
        if path.exists():
            result["scene_path"] = path
            result["scene_label"] = label
            break

    summary_candidates = [
        base / "5s 250w+" / "radar_library_summary.csv",
        base / "1s 含噪不含噪" / "radar_library_summary (1).csv",
        base / "radar_library_summary.csv",
        base / "radar_library_summary (1).csv",
    ]
    for path in summary_candidates:
        if path.exists():
            result["library_summary"] = path
            break

    modes_candidates = [
        base / "5s 250w+" / "radar_library_modes.csv",
        base / "1s 含噪不含噪" / "radar_library_modes (1).csv",
        base / "radar_library_modes.csv",
        base / "radar_library_modes (1).csv",
    ]
    for path in modes_candidates:
        if path.exists():
            result["library_modes"] = path
            break

    return result


class RadarSequenceDataset(Dataset):
    def __init__(self, features: np.ndarray, masks: np.ndarray, labels: np.ndarray) -> None:
        self.features = torch.from_numpy(features.astype(np.float32))
        self.masks = torch.from_numpy(masks.astype(bool))
        self.labels = torch.from_numpy(labels.astype(np.int64))

    def __len__(self) -> int:
        return self.features.shape[0]

    def __getitem__(self, idx: int) -> Tuple[Tensor, Tensor, Tensor]:
        return self.features[idx], self.masks[idx], self.labels[idx]


def _select_id_column(row: Dict[str, str]) -> Optional[str]:
    for candidate in ("emitter_id", "EmitterID", "ID", "RadarID", "radar_id"):
        if candidate in row:
            return candidate
    return None


def _select_feature_columns(row: Dict[str, str]) -> Tuple[List[str], Optional[str]]:
    feature_candidates = []
    for c in ("CF", "cf", "RF", "rf"):
        if c in row:
            feature_candidates.append(c)
            break
    if not feature_candidates:
        feature_candidates.append("RF")

    doa_column = next((c for c in ("DOA", "doa") if c in row), None)
    pw_column = next((c for c in ("PW", "pw") if c in row), None)
    pa_column = next((c for c in ("PA", "pa") if c in row), None)
    toa_column = next((c for c in ("TOA", "toa") if c in row), None)
    return [toa_column or "TOA", feature_candidates[0], doa_column or "DOA", pw_column or "PW", pa_column or "PA"], feature_candidates[0]


def _safe_float(value: object, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_integer_id(value: object) -> Optional[int]:
    try:
        if value is None or value == "":
            return None
        number = float(str(value).strip())
        if not number.is_integer():
            return None
        return int(number)
    except (TypeError, ValueError):
        return None


def _build_feature_matrix(rows: Sequence[Dict[str, str]], max_seq_len: int) -> Tuple[np.ndarray, np.ndarray]:
    if not rows:
        return np.zeros((max_seq_len, 8), dtype=np.float32), np.zeros((max_seq_len,), dtype=bool)

    # _select_feature_columns 返回 ([toa, cf, doa, pw, pa], cf_col)，取列表解包
    toa_col, cf_col, doa_col, pw_col, pa_col = _select_feature_columns(rows[0])[0]
    features: List[List[float]] = []
    prev_toa: Optional[float] = None
    prev_cf: Optional[float] = None
    prev_pw: Optional[float] = None
    prev_pa: Optional[float] = None

    for row in rows:
        toa = _safe_float(row.get(toa_col, 0.0))
        cf = _safe_float(row.get(cf_col, 0.0))
        doa = _safe_float(row.get(doa_col, 0.0))
        pw = _safe_float(row.get(pw_col, 0.0))
        pa = _safe_float(row.get(pa_col, 0.0))

        pri = 0.0 if prev_toa is None else toa - prev_toa
        dcf = 0.0 if prev_cf is None else cf - prev_cf
        dpw = 0.0 if prev_pw is None else pw - prev_pw
        dpa = 0.0 if prev_pa is None else pa - prev_pa

        features.append([pri, cf, doa, pw, pa, dcf, dpw, dpa])
        prev_toa = toa
        prev_cf = cf
        prev_pw = pw
        prev_pa = pa

    arr = np.asarray(features, dtype=np.float32)
    if arr.ndim != 2:
        arr = arr.reshape(-1, 8)

    if arr.shape[0] == 0:
        arr = np.zeros((1, 8), dtype=np.float32)

    # 清零时序特征（PRI/dCF/dPW/dPA），仅保留静态特征 CF/DOA/PW/PA。
    # 分选拆簇导致脉冲缺失，时序特征不可靠；参考成电2策略只用静态特征。
    arr[:, 0] = 0.0   # PRI
    arr[:, 5] = 0.0   # dCF
    arr[:, 6] = 0.0   # dPW
    arr[:, 7] = 0.0   # dPA

    # 对每个序列做轻量归一化，降低不同量纲影响。
    mean = arr.mean(axis=0, keepdims=True)
    std = arr.std(axis=0, keepdims=True)
    arr = (arr - mean) / (std + 1e-6)

    if arr.shape[0] > max_seq_len:
        arr = arr[:max_seq_len]

    padded = np.zeros((max_seq_len, 8), dtype=np.float32)
    mask = np.zeros((max_seq_len,), dtype=bool)
    length = min(arr.shape[0], max_seq_len)
    padded[:length] = arr[:length]
    mask[:length] = True
    return padded, mask


def _load_radar_library_labels(library_summary: Optional[Path]) -> Tuple[List[int], Dict[int, str]]:
    """读取雷达库中的真实型号标签。

    返回:
        radar_ids: 按雷达库文件顺序排列的 radar_id。
        id_to_name: radar_id -> 可读型号名称。
    """
    if library_summary is None or not library_summary.exists():
        return [], {}

    with library_summary.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))

    radar_ids: List[int] = []
    id_to_name: Dict[int, str] = {}
    for row in rows:
        radar_id = _parse_integer_id(row.get("radar_id"))
        if radar_id is None:
            continue
        name = (
            row.get("radar_model_ref")
            or row.get("model_key")
            or row.get("radar_model")
            or f"radar_id_{radar_id}"
        )
        radar_ids.append(radar_id)
        id_to_name[radar_id] = name
    return radar_ids, id_to_name


def build_sequence_dataset(
    scene_path: Optional[Path] = None,
    library_summary: Optional[Path] = None,
    max_seq_len: int = 128,
    max_samples: Optional[int] = None,
    skip_unknown: bool = True,
) -> Tuple[Dataset, List[str], Tuple[np.ndarray, np.ndarray, np.ndarray]]:
    if scene_path is None:
        raise FileNotFoundError("未找到输入场景 CSV。")

    with scene_path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))

    if not rows:
        raise ValueError(f"场景文件为空: {scene_path}")

    split_key = _select_id_column(rows[0])
    if split_key is None:
        raise ValueError(f"无法从 {scene_path} 中识别样本 ID 列。")

    grouped: Dict[str, List[Dict[str, str]]] = {}
    for row in rows:
        key = str(row.get(split_key, ""))
        grouped.setdefault(key, []).append(row)

    library_order, library_id_to_name = _load_radar_library_labels(library_summary)

    # 关键逻辑：场景文件中的 emitter_id/ID 本身就是监督标签来源。
    # 只有当该 ID 能在雷达库 radar_id 中找到时，才把它作为已知雷达型号样本；
    # 否则这些大概率是噪声、虚假脉冲簇或未知目标，不应被硬分到某个型号。
    observed_known_ids = {
        parsed_id
        for parsed_id in (_parse_integer_id(key) for key in grouped)
        if parsed_id is not None and (not library_id_to_name or parsed_id in library_id_to_name)
    }
    if not observed_known_ids:
        raise ValueError("没有找到可用于监督训练的已知 emitter_id/ID。")

    if library_order:
        ordered_class_ids = [radar_id for radar_id in library_order if radar_id in observed_known_ids]
        ordered_class_ids += sorted(observed_known_ids.difference(ordered_class_ids))
    else:
        ordered_class_ids = sorted(observed_known_ids)

    class_names = [library_id_to_name.get(radar_id, f"radar_id_{radar_id}") for radar_id in ordered_class_ids]
    label_by_radar_id = {radar_id: idx for idx, radar_id in enumerate(ordered_class_ids)}

    feature_list: List[np.ndarray] = []
    mask_list: List[np.ndarray] = []
    label_list: List[int] = []
    skipped_unknown = 0
    unknown_label: Optional[int] = None

    for key, group_rows in sorted(grouped.items(), key=lambda item: len(item[1]), reverse=True):
        radar_id = _parse_integer_id(key)
        if radar_id not in label_by_radar_id:
            if skip_unknown:
                skipped_unknown += 1
                continue
            if unknown_label is None:
                unknown_label = len(class_names)
                class_names.append(UNKNOWN_LABEL)
            label = unknown_label
        else:
            label = label_by_radar_id[radar_id]

        toa_column = _select_feature_columns(group_rows[0])[0][0]
        group_rows_sorted = sorted(group_rows, key=lambda row: _safe_float(row.get(toa_column, 0.0)))
        features, mask = _build_feature_matrix(group_rows_sorted, max_seq_len=max_seq_len)
        feature_list.append(features)
        mask_list.append(mask)
        label_list.append(label)
        if max_samples is not None and len(feature_list) >= max_samples:
            break

    if not feature_list:
        raise ValueError(
            "没有从场景 CSV 中构造出任何已知雷达序列；"
            f"跳过未知/噪声簇数量: {skipped_unknown}。"
        )

    features_array = np.stack(feature_list, axis=0)
    masks_array = np.stack(mask_list, axis=0)
    labels_array = np.asarray(label_list, dtype=np.int64)

    dataset = RadarSequenceDataset(features_array, masks_array, labels_array)
    return dataset, class_names, (features_array, masks_array, labels_array)


def build_and_train_model(
    base_dir: Optional[Path] = None,
    max_seq_len: int = 128,
    epochs: int = 2,
    batch_size: int = 8,
    max_samples: Optional[int] = None,
    skip_unknown: bool = True,
) -> Tuple[RadarModelCNNTransformer, List[str], RadarModelConfig, Dataset]:
    paths = find_workspace_data_paths(base_dir)
    scene_path = paths.get("scene_path")
    library_summary = paths.get("library_summary")
    if scene_path is None:
        raise FileNotFoundError("未找到可用的场景 CSV 文件。")

    dataset, class_names, _ = build_sequence_dataset(
        scene_path=scene_path,
        library_summary=library_summary,
        max_seq_len=max_seq_len,
        max_samples=max_samples,
        skip_unknown=skip_unknown,
    )
    if len(class_names) < 2:
        raise ValueError("分类训练至少需要 2 个已知雷达型号样本。")

    cfg = RadarModelConfig(
        input_dim=8,
        num_classes=len(class_names),
        max_seq_len=max_seq_len,
    )
    model = RadarModelCNNTransformer(cfg)
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3)
    loader = DataLoader(dataset, batch_size=min(batch_size, len(dataset)), shuffle=True)

    model.train()
    for epoch in range(epochs):
        epoch_loss = 0.0
        for batch_features, batch_mask, batch_labels in loader:
            optimizer.zero_grad(set_to_none=True)
            outputs = model(batch_features, batch_mask)
            loss = radar_model_loss(outputs["logits"], batch_labels)
            loss.backward()
            optimizer.step()
            epoch_loss += float(loss.item())
        print(f"epoch {epoch + 1}/{epochs} loss={epoch_loss / max(1, len(loader)):.4f}")

    return model, class_names, cfg, dataset


class ConvBNAct(nn.Module):
    def __init__(
        self,
        in_channels: int,
        out_channels: int,
        kernel_size: int,
        dropout: float,
        dilation: int = 1,
    ) -> None:
        super().__init__()
        padding = dilation * (kernel_size - 1) // 2
        self.block = nn.Sequential(
            nn.Conv1d(
                in_channels,
                out_channels,
                kernel_size=kernel_size,
                stride=1,
                padding=padding,
                dilation=dilation,
                bias=False,
            ),
            nn.BatchNorm1d(out_channels),
            nn.GELU(),
            nn.Dropout(dropout),
        )

    def forward(self, x: Tensor) -> Tensor:
        return self.block(x)


class MultiScaleCNN(nn.Module):
    """多尺度局部特征提取，输入 [B,L,D]，输出 [B,L,C]。"""

    def __init__(self, cfg: RadarModelConfig) -> None:
        super().__init__()
        self.branches = nn.ModuleList(
            [
                nn.Sequential(
                    ConvBNAct(
                        cfg.input_dim,
                        cfg.cnn_branch_channels,
                        kernel_size=k,
                        dropout=cfg.cnn_dropout,
                    ),
                    ConvBNAct(
                        cfg.cnn_branch_channels,
                        cfg.cnn_branch_channels,
                        kernel_size=k,
                        dropout=cfg.cnn_dropout,
                    ),
                )
                for k in cfg.cnn_kernel_sizes
            ]
        )

        concat_dim = cfg.cnn_branch_channels * len(cfg.cnn_kernel_sizes)
        self.merge = nn.Sequential(
            nn.Conv1d(concat_dim, cfg.cnn_out_dim, kernel_size=1, bias=False),
            nn.BatchNorm1d(cfg.cnn_out_dim),
            nn.GELU(),
            nn.Dropout(cfg.cnn_dropout),
        )
        self.residual = nn.Sequential(
            nn.Conv1d(cfg.input_dim, cfg.cnn_out_dim, kernel_size=1, bias=False),
            nn.BatchNorm1d(cfg.cnn_out_dim),
        )
        self.activation = nn.GELU()

    def forward(self, x: Tensor, mask: Tensor) -> Tensor:
        if x.ndim != 3 or mask.ndim != 2:
            raise ValueError("x 应为 [B,L,D]，mask 应为 [B,L]。")
        if x.shape[:2] != mask.shape:
            raise ValueError("x 的前两维必须与 mask 一致。")

        z = x.transpose(1, 2)  # [B,D,L]
        branch_features = [branch(z) for branch in self.branches]
        merged = self.merge(torch.cat(branch_features, dim=1))
        output = self.activation(merged + self.residual(z))
        output = output * mask.unsqueeze(1).to(output.dtype)
        return output.transpose(1, 2)  # [B,L,C]


class LearnablePositionEncoding(nn.Module):
    def __init__(self, max_seq_len: int, d_model: int) -> None:
        super().__init__()
        self.embedding = nn.Parameter(torch.zeros(1, max_seq_len, d_model))
        nn.init.trunc_normal_(self.embedding, std=0.02)

    def forward(self, x: Tensor) -> Tensor:
        if x.shape[1] > self.embedding.shape[1]:
            raise ValueError("输入序列长度超过位置编码最大长度。")
        return x + self.embedding[:, : x.shape[1]]


class SinusoidalPositionEncoding(nn.Module):
    def __init__(self, max_seq_len: int, d_model: int) -> None:
        super().__init__()
        position = torch.arange(max_seq_len, dtype=torch.float32).unsqueeze(1)
        div_term = torch.exp(
            torch.arange(0, d_model, 2, dtype=torch.float32)
            * (-math.log(10000.0) / d_model)
        )
        pe = torch.zeros(max_seq_len, d_model)
        pe[:, 0::2] = torch.sin(position * div_term)
        if d_model % 2 == 0:
            pe[:, 1::2] = torch.cos(position * div_term)
        else:
            pe[:, 1::2] = torch.cos(position * div_term[:-1])
        self.register_buffer("pe", pe.unsqueeze(0), persistent=False)

    def forward(self, x: Tensor) -> Tensor:
        if x.shape[1] > self.pe.shape[1]:
            raise ValueError("输入序列长度超过位置编码最大长度。")
        return x + self.pe[:, : x.shape[1]].to(dtype=x.dtype)


class TransformerBackbone(nn.Module):
    """全局时序关系建模。"""

    def __init__(self, cfg: RadarModelConfig) -> None:
        super().__init__()
        self.input_projection = nn.Linear(cfg.cnn_out_dim, cfg.d_model)
        self.position = (
            LearnablePositionEncoding(cfg.max_seq_len, cfg.d_model)
            if cfg.learnable_position
            else SinusoidalPositionEncoding(cfg.max_seq_len, cfg.d_model)
        )
        encoder_layer = nn.TransformerEncoderLayer(
            d_model=cfg.d_model,
            nhead=cfg.nhead,
            dim_feedforward=cfg.dim_feedforward,
            dropout=cfg.transformer_dropout,
            activation="gelu",
            batch_first=True,
            norm_first=cfg.norm_first,
        )
        self.encoder = nn.TransformerEncoder(
            encoder_layer,
            num_layers=cfg.num_transformer_layers,
            norm=nn.LayerNorm(cfg.d_model),
        )
        self.dropout = nn.Dropout(cfg.transformer_dropout)

    def forward(self, local_features: Tensor, mask: Tensor) -> Tensor:
        z = self.input_projection(local_features)
        z = self.dropout(self.position(z))
        # PyTorch 中 True 表示要屏蔽的位置，因此对有效 mask 取反。
        output = self.encoder(z, src_key_padding_mask=~mask)
        return output * mask.unsqueeze(-1).to(output.dtype)


class SEChannelAttention(nn.Module):
    """带有效位置掩码的 SE 通道注意力。"""

    def __init__(self, channels: int, reduction: int = 8) -> None:
        super().__init__()
        hidden = max(channels // reduction, 8)
        self.fc = nn.Sequential(
            nn.Linear(channels, hidden),
            nn.GELU(),
            nn.Linear(hidden, channels),
            nn.Sigmoid(),
        )

    def forward(self, x: Tensor, mask: Tensor) -> Tensor:
        valid = mask.unsqueeze(-1).to(x.dtype)
        descriptor = (x * valid).sum(dim=1) / valid.sum(dim=1).clamp_min(1.0)
        weight = self.fc(descriptor).unsqueeze(1)
        return x * weight * valid


class MaskedAttentionPooling(nn.Module):
    """对有效脉冲位置进行时序注意力池化。"""

    def __init__(self, input_dim: int) -> None:
        super().__init__()
        hidden = max(input_dim // 2, 64)
        self.score = nn.Sequential(
            nn.Linear(input_dim, hidden),
            nn.Tanh(),
            nn.Linear(hidden, 1, bias=False),
        )

    def forward(self, x: Tensor, mask: Tensor) -> Tuple[Tensor, Tensor]:
        scores = self.score(x).squeeze(-1)
        scores = scores.masked_fill(~mask, torch.finfo(scores.dtype).min)
        weights = torch.softmax(scores, dim=-1)
        weights = torch.where(
            mask.any(dim=1, keepdim=True),
            weights,
            torch.zeros_like(weights),
        )
        pooled = torch.sum(x * weights.unsqueeze(-1), dim=1)
        return pooled, weights


class RadarModelCNNTransformer(nn.Module):
    """CNN-Transformer 雷达型号识别网络。"""

    def __init__(self, cfg: RadarModelConfig) -> None:
        super().__init__()
        cfg.validate()
        self.cfg = cfg

        self.cnn = MultiScaleCNN(cfg)
        self.transformer = TransformerBackbone(cfg)

        self.fusion = nn.Sequential(
            nn.Linear(cfg.cnn_out_dim + cfg.d_model, cfg.fusion_dim),
            nn.LayerNorm(cfg.fusion_dim),
            nn.GELU(),
            nn.Dropout(cfg.classifier_dropout),
        )
        self.se = SEChannelAttention(cfg.fusion_dim, cfg.se_reduction)
        self.pooling = MaskedAttentionPooling(cfg.fusion_dim)

        self.feature_head = nn.Sequential(
            nn.Linear(cfg.fusion_dim, cfg.classifier_hidden_dim),
            nn.LayerNorm(cfg.classifier_hidden_dim),
            nn.GELU(),
            nn.Dropout(cfg.classifier_dropout),
        )
        self.classifier = nn.Linear(cfg.classifier_hidden_dim, cfg.num_classes)

        self._init_parameters()

    def _init_parameters(self) -> None:
        for module in self.modules():
            if isinstance(module, nn.Linear):
                nn.init.trunc_normal_(module.weight, std=0.02)
                if module.bias is not None:
                    nn.init.zeros_(module.bias)
            elif isinstance(module, nn.Conv1d):
                nn.init.kaiming_normal_(
                    module.weight,
                    mode="fan_out",
                    nonlinearity="relu",
                )

    def forward(self, x: Tensor, mask: Tensor) -> Dict[str, Tensor]:
        if x.ndim != 3:
            raise ValueError("x 必须为 [B,L,D]。")
        if mask.ndim != 2:
            raise ValueError("mask 必须为 [B,L]。")
        if x.shape[:2] != mask.shape:
            raise ValueError("x 的 [B,L] 必须与 mask 一致。")
        if x.shape[-1] != self.cfg.input_dim:
            raise ValueError(
                f"输入特征维度为 {x.shape[-1]}，"
                f"但模型要求 {self.cfg.input_dim}。"
            )
        if x.shape[1] > self.cfg.max_seq_len:
            raise ValueError("输入序列长度超过 max_seq_len。")
        if not torch.all(mask.any(dim=1)):
            raise ValueError("每个样本至少需要一个有效脉冲。")

        mask = mask.bool()
        x = x * mask.unsqueeze(-1).to(x.dtype)

        local_features = self.cnn(x, mask)
        global_features = self.transformer(local_features, mask)

        fused = torch.cat([local_features, global_features], dim=-1)
        fused = self.fusion(fused)
        fused = self.se(fused, mask)

        pooled, temporal_weights = self.pooling(fused, mask)
        features = self.feature_head(pooled)
        logits = self.classifier(features)
        probabilities = torch.softmax(logits, dim=-1)
        confidence, predictions = probabilities.max(dim=-1)

        return {
            "logits": logits,
            "probabilities": probabilities,
            "predictions": predictions,
            "confidence": confidence,
            "features": features,
            "temporal_weights": temporal_weights,
            "local_features": local_features,
            "global_features": global_features,
        }


def radar_model_loss(
    logits: Tensor,
    labels: Tensor,
    class_weights: Optional[Tensor] = None,
    label_smoothing: float = 0.0,
) -> Tensor:
    """雷达型号分类交叉熵损失。"""
    return F.cross_entropy(
        logits,
        labels,
        weight=class_weights,
        label_smoothing=label_smoothing,
    )


@torch.no_grad()
def predict_radar_models(
    model: RadarModelCNNTransformer,
    x: Tensor,
    mask: Tensor,
    class_names: Sequence[str],
    confidence_threshold: float = 0.60,
) -> List[Dict[str, object]]:
    """批量型号识别。"""
    model.eval()
    outputs = model(x, mask)

    probabilities = outputs["probabilities"].detach().cpu()
    predictions = outputs["predictions"].detach().cpu()
    confidence = outputs["confidence"].detach().cpu()

    results: List[Dict[str, object]] = []
    for i in range(x.shape[0]):
        class_index = int(predictions[i].item())
        if class_index >= len(class_names):
            raise IndexError("class_names 长度与模型类别数不一致。")
        conf = float(confidence[i].item())
        results.append(
            {
                "class_index": class_index,
                "radar_model": class_names[class_index],
                "confidence": conf,
                "low_confidence": conf < confidence_threshold,
                "probabilities": probabilities[i].tolist(),
            }
        )
    return results


def save_checkpoint(
    path: str | Path,
    model: RadarModelCNNTransformer,
    class_names: Sequence[str],
    normalization_stats: Optional[Dict[str, Sequence[float]]] = None,
) -> None:
    """保存网络、类别名称和训练集标准化参数。"""
    torch.save(
        {
            "config": model.cfg.__dict__,
            "model_state_dict": model.state_dict(),
            "class_names": list(class_names),
            "normalization_stats": normalization_stats,
        },
        str(path),
    )


def load_checkpoint(
    path: str | Path,
    device: torch.device,
) -> Tuple[RadarModelCNNTransformer, Dict[str, object]]:
    """加载网络检查点。"""
    checkpoint = torch.load(str(path), map_location=device)
    cfg = RadarModelConfig(**checkpoint["config"])
    model = RadarModelCNNTransformer(cfg).to(device)
    model.load_state_dict(checkpoint["model_state_dict"])
    return model, checkpoint


def demo() -> None:
    """随机数据前向传播示例。"""
    torch.manual_seed(42)

    cfg = RadarModelConfig(
        input_dim=8,
        num_classes=12,
        max_seq_len=256,
        cnn_branch_channels=48,
        cnn_out_dim=144,
        d_model=144,
        nhead=6,
        num_transformer_layers=3,
        dim_feedforward=384,
        fusion_dim=192,
        classifier_hidden_dim=128,
    )

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = RadarModelCNNTransformer(cfg).to(device)

    batch_size, seq_len = 4, 128
    x = torch.randn(batch_size, seq_len, cfg.input_dim, device=device)
    mask = torch.ones(batch_size, seq_len, dtype=torch.bool, device=device)

    # 模拟变长簇级序列。
    mask[1, 110:] = False
    mask[2, 93:] = False
    mask[3, 76:] = False
    x = x * mask.unsqueeze(-1)

    outputs = model(x, mask)
    print("device:", device)
    print("logits shape:", tuple(outputs["logits"].shape))
    print("predictions:", outputs["predictions"].tolist())
    print("confidence:", outputs["confidence"].tolist())

    class_names = [f"RadarType_{i:02d}" for i in range(cfg.num_classes)]
    results = predict_radar_models(
        model,
        x,
        mask,
        class_names=class_names,
        confidence_threshold=0.60,
    )
    for result in results:
        print(result)


if __name__ == "__main__":
    demo()
