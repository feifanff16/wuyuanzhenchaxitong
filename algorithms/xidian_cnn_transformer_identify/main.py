"""Platform adapter for the Xidian CNN-Transformer radar recognition algorithm.

这是 CNN-Transformer 推理适配层：只有完整的预训练 checkpoint
（包含与训练一致的 class_names）并成功推理时才产出识别结果。

原算法文件：cnn_transformer_radar_model-1.py（文件名带 '-' 不能直接 import，
需用 importlib 加载）。该文件已定义：
- RadarModelCNNTransformer（网络）
- load_checkpoint(model_path, device) -> (model, checkpoint_dict)
- predict_radar_models(model, x, mask, class_names, confidence_threshold)
- _build_feature_matrix(rows, max_seq_len) -> (x_array, mask_array)
- build_sequence_dataset(...)（训练用，本适配器不用）

输入：分选结果 CSV（平台标准字段 pulse_index/toa_s/rf_MHz/pw_us/pa_dBm/doa_deg/emitter_cluster_id）。
输出：识别结果 CSV（recognition_result.csv，9 个标准字段）。
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any

# 单线程，避免 torch 在算法目录内开多线程影响其他算法子进程。
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

import numpy as np
import pandas as pd


def _load_label_helpers():
    shared_path = Path(__file__).resolve().parents[1] / "shared" / "radar_library_labels.py"
    spec = importlib.util.spec_from_file_location("_radar_library_labels_xidian", shared_path)
    if not spec or not spec.loader:
        raise RuntimeError(f"无法加载型号库标签校验模块: {shared_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_LABELS = _load_label_helpers()

OUTPUT_COLUMNS = [
    "emitter_cluster_id",
    "predicted_radar_id",
    "raw_class_index",
    "raw_algorithm_label",
    "is_unknown",
    "radar_type",
    "work_mode",
    "frequency_range_MHz",
    "pw_range_us",
    "pri_feature",
    "doa_range_deg",
    "confidence",
    "matched_target_id",
]


def _plugin_dir() -> Path:
    return Path(__file__).resolve().parent


def _load_original_module():
    """原文件名 cnn_transformer_radar_model-1.py 含 '-'，用 importlib 加载。"""
    src = _plugin_dir() / "cnn_transformer_radar_model-1.py"
    if not src.exists():
        raise FileNotFoundError(f"原始算法文件缺失: {src}")
    spec = importlib.util.spec_from_file_location("cnn_transformer_model", src)
    if not spec or not spec.loader:
        raise RuntimeError(f"无法加载算法模块: {src}")
    module = importlib.util.module_from_spec(spec)
    # 必须先注册到 sys.modules，否则模块内的 @dataclass 装饰器会因
    # sys.modules.get(cls.__module__) 返回 None 而报 AttributeError
    sys.modules["cnn_transformer_model"] = module
    sys.path.insert(0, str(_plugin_dir()))
    spec.loader.exec_module(module)
    return module


def _format_range(values, precision: int) -> str:
    clean = [float(v) for v in values if v is not None and np.isfinite(v)]
    if not clean:
        return ""
    return f"{min(clean):.{precision}f},{max(clean):.{precision}f}"


def _to_float(values):
    return pd.to_numeric(pd.Series(values), errors="coerce")


def _cluster_stats(group: pd.DataFrame) -> dict[str, Any]:
    """从簇内脉冲统计频率范围、脉宽范围、DOA 范围。"""
    return {
        "frequency_range_MHz": _format_range(group["rf_MHz"].tolist(), 2),
        "pw_range_us": _format_range(group["pw_us"].tolist(), 3),
        "doa_range_deg": _format_range(group["doa_deg"].tolist(), 2),
        "pulse_count": int(len(group)),
    }


def _load_radar_library_features(json_path: Path) -> dict[int, dict]:
    """加载雷达库特征范围，返回 {radar_id: {rf/pw/doa stats}}。"""
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    lib: dict[int, dict] = {}
    for m in data["models"]:
        rid = int(m["radar_id"])
        rf = m["features"]["rf_MHz"]
        pw = m["features"]["pw_us"]
        doa = m["features"]["doa_deg"]
        lib[rid] = {
            "canonical_name": m["canonical_name"],
            "rf_median": rf["median"],
            "rf_p05": rf["p05"],
            "rf_p95": rf["p95"],
            "pw_median": pw["median"],
            "pw_p05": pw["p05"],
            "pw_p95": pw["p95"],
            "doa_median": doa["median"],
            "doa_p05": doa["p05"],
            "doa_p95": doa["p95"],
        }
    return lib


def _match_cluster_to_library(
    rf_median: float, pw_median: float, doa_median: float,
    lib: dict[int, dict],
) -> tuple[int, float]:
    """用 RF/PW/DOA 中值与雷达库匹配，返回 (最佳 radar_id, 分数)。

    分数 = w_rf*rf_score + w_pw*pw_score + w_doa*doa_score
    每项落在库 p05-p95 区间得 1.0，越远分越低。
    """
    best_id = 0
    best_score = -999.0
    w_rf, w_pw, w_doa = 0.4, 0.3, 0.3

    for rid, entry in lib.items():
        def _score(val, p05, p95):
            span = p95 - p05
            if span <= 0:
                return 1.0 if abs(val - p05) < 1e-6 else 0.5
            if p05 <= val <= p95:
                return 1.0
            dist = min(abs(val - p05), abs(val - p95)) / span
            return max(0.0, 1.0 - dist)

        rf_s = _score(rf_median, entry["rf_p05"], entry["rf_p95"])
        pw_s = _score(pw_median, entry["pw_p05"], entry["pw_p95"])
        doa_s = _score(doa_median, entry["doa_p05"], entry["doa_p95"])
        total = w_rf * rf_s + w_pw * pw_s + w_doa * doa_s

        if total > best_score:
            best_score = total
            best_id = rid

    return best_id, best_score


def _loaded_model_num_classes(model) -> int:
    """从加载后模型的有效配置和分类头交叉确认实际类别数。"""
    candidates: dict[str, int] = {}
    cfg_num_classes = getattr(getattr(model, "cfg", None), "num_classes", None)
    classifier_out_features = getattr(getattr(model, "classifier", None), "out_features", None)

    for source, value in {
        "model.cfg.num_classes": cfg_num_classes,
        "model.classifier.out_features": classifier_out_features,
    }.items():
        if isinstance(value, (int, np.integer)) and not isinstance(value, bool) and int(value) > 0:
            candidates[source] = int(value)

    if not candidates:
        raise ValueError("无法从加载后模型确定实际类别数")
    if len(set(candidates.values())) != 1:
        details = ", ".join(f"{source}={value}" for source, value in candidates.items())
        raise ValueError(f"加载后模型的类别数不一致: {details}")
    return next(iter(candidates.values()))


def _recognize_with_model(orig_module, df: pd.DataFrame, model_path: Path, params: dict) -> list[dict]:
    """加载预训练权重，对每个预测簇做神经识别。"""
    import torch

    device = torch.device("cpu")
    model, ckpt = orig_module.load_checkpoint(model_path, device)
    class_names_value = ckpt.get("class_names")
    if (
        not isinstance(class_names_value, (list, tuple))
        or not class_names_value
        or any(not isinstance(name, str) or not name.strip() for name in class_names_value)
    ):
        raise ValueError("checkpoint 缺少有效的 class_names，无法确定训练类别顺序")
    class_names = list(class_names_value)
    model_num_classes = _loaded_model_num_classes(model)
    checkpoint_config = ckpt.get("config")
    if isinstance(checkpoint_config, dict) and checkpoint_config.get("num_classes") is not None:
        expected_classes = int(checkpoint_config["num_classes"])
        if expected_classes != model_num_classes:
            raise ValueError(
                "checkpoint 训练配置 num_classes 与加载后模型实际类别数不一致: "
                f"{expected_classes} != {model_num_classes}"
            )
    if len(class_names) != model_num_classes:
        raise ValueError(
            "checkpoint class_names 长度与模型实际类别数/num_classes 不一致: "
            f"{len(class_names)} != {model_num_classes}"
        )
    labels_csv = params.get("_radar_library_labels_csv")
    if not labels_csv:
        raise ValueError("平台未提供 _radar_library_labels_csv，无法验证模型类别")
    class_radar_ids = _LABELS.resolve_label_names(class_names, labels_csv)

    # 加载雷达库特征（RF/PW/DOA 范围），用于识别结果门控
    library_json = _plugin_dir() / "library" / "radar_library_v1_seed.json"
    radar_lib: dict[int, dict] = {}
    if library_json.is_file():
        try:
            radar_lib = _load_radar_library_features(library_json)
        except Exception:
            pass  # 库加载失败不影响推理，仅跳过门控
    model.eval()

    max_seq_len = int(params.get("max_seq_len", 128))
    conf_threshold = float(params.get("confidence_threshold", 0.60))
    window = max_seq_len
    stride = max_seq_len  # 无重叠滑窗，减少 CPU 推理量
    max_windows_per_cluster = 30  # 大簇最多取 30 个均匀分布的窗口

    rows = []
    for cluster_id, group in df.groupby("emitter_cluster_id"):
        if not cluster_id:
            continue
        stats = _cluster_stats(group)
        # 按 TOA 排序后构造算法期望行格式
        group_sorted = group.sort_values("toa_s")
        algo_rows = []
        for _, r in group_sorted.iterrows():
            algo_rows.append({
                "TOA": float(r["toa_s"]) if pd.notna(r.get("toa_s")) else 0.0,
                "CF": float(r["rf_MHz"]) * 1_000_000.0 if pd.notna(r.get("rf_MHz")) else 0.0,
                "PW": float(r["pw_us"]) / 1_000_000.0 if pd.notna(r.get("pw_us")) else 0.0,
                "DOA": float(r["doa_deg"]) if pd.notna(r.get("doa_deg")) else 0.0,
                "PA": float(r["pa_dBm"]) if pd.notna(r.get("pa_dBm")) else 0.0,
            })

        # 滑窗，大簇均匀采样上限
        n = len(algo_rows)
        if n <= window:
            starts = [0]
        else:
            all_starts = list(range(0, n - window + 1, stride))
            if all_starts[-1] + window < n:
                all_starts.append(n - window)
            if len(all_starts) <= max_windows_per_cluster:
                starts = all_starts
            else:
                indices = np.linspace(0, len(all_starts) - 1, max_windows_per_cluster, dtype=int)
                starts = [all_starts[i] for i in indices]

        # 批量推理所有窗口
        batch_features = []
        batch_masks = []
        for start in starts:
            win_rows = algo_rows[start:start + window]
            x_np, mask_np = orig_module._build_feature_matrix(win_rows, max_seq_len)
            batch_features.append(x_np)
            batch_masks.append(mask_np)

        x_tensor = torch.from_numpy(np.stack(batch_features, axis=0)).float().to(device)
        mask_tensor = torch.from_numpy(np.stack(batch_masks, axis=0)).bool().to(device)

        with torch.no_grad():
            predictions = orig_module.predict_radar_models(
                model, x_tensor, mask_tensor, class_names, confidence_threshold=conf_threshold,
            )
        if not predictions:
            raise RuntimeError(f"簇 {cluster_id} 推理未返回预测结果")

        # 投票：按 class_index 聚合高置信度窗口
        votes: dict[int, list[float]] = {}
        for pred in predictions:
            ci = int(pred["class_index"])
            conf = float(pred.get("confidence", 0))
            if conf >= conf_threshold:
                votes.setdefault(ci, []).append(conf)

        if votes:
            # 按窗口数降序 → 平均置信度降序，选出获胜类别
            best_class = max(votes, key=lambda k: (len(votes[k]), sum(votes[k]) / len(votes[k])))
            class_index = best_class
            raw_label = class_names[class_index]
            cnn_radar_id: int | str = class_radar_ids[class_index]
            cnn_confidence = sum(votes[best_class]) / len(votes[best_class])
        else:
            # 无窗口通过阈值
            class_index = int(predictions[0]["class_index"])
            raw_label = class_names[class_index]
            cnn_radar_id = ""
            cnn_confidence = float(predictions[0].get("confidence", 0))

        # ── 雷达库 RF/PW/DOA 匹配门控 ──
        if radar_lib:
            rf_med = float(group["rf_MHz"].median())
            pw_med = float(group["pw_us"].median())
            doa_med = float(group["doa_deg"].median())
            lib_best_id, lib_score = _match_cluster_to_library(rf_med, pw_med, doa_med, radar_lib)

            # 决策：CNN 与库匹配结果融合
            if cnn_radar_id and int(cnn_radar_id) == lib_best_id:
                # 一致 → 直接用 CNN 结果
                predicted_radar_id = cnn_radar_id
                is_unknown = False
                confidence = cnn_confidence
                radar_type = raw_label
            elif lib_score >= 0.7:
                # 库匹配置信度高 → 用库匹配覆盖 CNN
                predicted_radar_id = lib_best_id
                is_unknown = False
                confidence = lib_score
                radar_type = radar_lib.get(lib_best_id, {}).get("canonical_name", raw_label)
                # 找对应的 class_index
                lib_name = radar_lib.get(lib_best_id, {}).get("canonical_name", "")
                if lib_name and lib_name in class_names:
                    class_index = class_names.index(lib_name)
                    raw_label = lib_name
            elif cnn_radar_id and cnn_confidence >= 0.7:
                # CNN 高置信 + 库匹配分不高 → 保留 CNN 但降低置信度
                predicted_radar_id = cnn_radar_id
                is_unknown = False
                confidence = cnn_confidence * 0.7
                radar_type = raw_label
            elif lib_score >= 0.4:
                # 库匹配勉强可用
                predicted_radar_id = lib_best_id
                is_unknown = False
                confidence = lib_score
                radar_type = radar_lib.get(lib_best_id, {}).get("canonical_name", raw_label)
                if radar_type in class_names:
                    class_index = class_names.index(radar_type)
                    raw_label = radar_type
            else:
                predicted_radar_id = ""
                is_unknown = True
                confidence = max(cnn_confidence, lib_score) if isinstance(cnn_confidence, (int, float)) else 0.0
                radar_type = "未知"
        elif cnn_radar_id:
            # 无雷达库 → 纯 CNN 模式
            predicted_radar_id = cnn_radar_id
            is_unknown = False
            confidence = cnn_confidence
            radar_type = raw_label
        else:
            predicted_radar_id = ""
            is_unknown = True
            confidence = cnn_confidence if isinstance(cnn_confidence, (int, float)) else 0.0
            radar_type = "未知"

        rows.append({
            "emitter_cluster_id": cluster_id,
            "predicted_radar_id": predicted_radar_id,
            "raw_class_index": class_index,
            "raw_algorithm_label": raw_label,
            "is_unknown": is_unknown,
            "radar_type": radar_type,
            "work_mode": "未知",
            "frequency_range_MHz": stats["frequency_range_MHz"],
            "pw_range_us": stats["pw_range_us"],
            "pri_feature": f"簇脉冲数:{stats['pulse_count']}",
            "doa_range_deg": stats["doa_range_deg"],
            "confidence": confidence,
            "matched_target_id": "",
        })
    return rows


def run(config: dict) -> dict:
    """平台算法入口。

    config 结构：{task_id, input_file, output_dir, params, algorithm}
    返回：{output_file, emitters_recognized, ...}
    """
    plugin_dir = _plugin_dir()
    input_file = Path(config["input_file"])
    output_dir = Path(config["output_dir"])
    output_dir.mkdir(parents=True, exist_ok=True)
    params = dict(config.get("params") or {})
    algorithm_id = str((config.get("algorithm") or {}).get("algorithm_id") or "xidian_cnn_transformer_identify")
    result_dir = output_dir
    result_dir.mkdir(parents=True, exist_ok=True)

    # 读分选结果
    df = pd.read_csv(input_file, encoding="utf-8-sig")
    if df.empty:
        raise ValueError("输入 CSV 无数据行，请检查文件内容")
    required = {"emitter_cluster_id", "toa_s", "rf_MHz", "pw_us", "pa_dBm", "doa_deg"}
    missing = required - set(df.columns)
    if missing:
        raise RuntimeError(f"输入 CSV 缺列: {sorted(missing)}")

    # 仅推理模式，禁止训练
    runtime_mode = str(params.get("runtime_mode", "pretrained_inference")).lower()
    if runtime_mode in {"train", "training", "retrain"}:
        raise ValueError("本适配器仅支持推理；训练请使用原算法的训练脚本")

    output_path = result_dir / f"{algorithm_id}_recognition_result.csv"
    model_path = plugin_dir / params.get("model_path", "radar_cnn_transformer.pth")

    if not model_path.exists():
        raise FileNotFoundError(f"未找到预训练权重: {model_path}")

    # 有权重：真正调模型识别；加载或推理失败必须向平台传播。
    orig_module = _load_original_module()
    rows = _recognize_with_model(orig_module, df, model_path, params)

    pd.DataFrame(rows)[OUTPUT_COLUMNS].to_csv(output_path, index=False, encoding="utf-8-sig")
    platform_output = output_dir / "recognition_result.csv"
    pd.DataFrame(rows)[OUTPUT_COLUMNS].to_csv(platform_output, index=False, encoding="utf-8-sig")

    emitters_recognized = sum(1 for r in rows if r["radar_type"] != "未知")
    return {
        "output_file": str(platform_output),
        "emitters_recognized": emitters_recognized,
        "status": "success",
    }


def _read_platform_config(max_bytes: int = 10 * 1024 * 1024) -> dict[str, Any]:
    """Read one bounded JSON payload from fd 0 for standalone adapter debugging."""
    raw = os.read(0, max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError("stdin JSON payload exceeds 10MiB limit")
    if not raw.strip():
        raise ValueError("stdin JSON payload is empty")
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("stdin JSON payload must be an object")
    return payload


if __name__ == "__main__":
    # 子进程独立运行时（平台 _run_plugin 用 python -c，不会走这里，但保留便于手动调试）
    config = _read_platform_config()
    result = run(config)
    print(json.dumps(result, ensure_ascii=False))
