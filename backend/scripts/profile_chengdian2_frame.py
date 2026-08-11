"""成电2 单帧性能剖析：测量一帧 Sort() 的耗时，定位瓶颈。

背景：chengdian2 在 50 万行数据上超时。frame_count=100（TOA 跨度 1 秒 / 0.01s 帧），
每帧约 5000 脉冲。本脚本测量单帧 Sort() 耗时，并测试 frame_time 增大后的效果。

用法：
    cd backend && .venv/Scripts/python.exe scripts/profile_chengdian2_frame.py
"""

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

BACKEND = Path(__file__).resolve().parent.parent
PROJECT = BACKEND.parent
ALGO_DIR = PROJECT / "algorithms" / "chengdian2_sorting"
sys.path.insert(0, str(ALGO_DIR))

# 先加载 main.py 触发 numba fallback（ClusteringandSorting 直接 import numba）
import importlib.util
main_spec = importlib.util.spec_from_file_location("cd2_main", ALGO_DIR / "main.py")
main_mod = importlib.util.module_from_spec(main_spec)
main_spec.loader.exec_module(main_mod)
main_mod._install_numba_fallback()  # 注入假的 numba 模块

# 现在可以加载 ClusteringandSorting 了
spec = importlib.util.spec_from_file_location("cas", ALGO_DIR / "ClusteringandSorting.py")
cas = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cas)


def load_frame(n_pulses=None):
    """从真实数据加载一帧（10ms 窗口）的脉冲。"""
    df = pd.read_csv(PROJECT / "dataset" / "PDW_receiver_1.csv", encoding="utf-8-sig")
    # 取第一个 10ms 窗口
    toa = df["TOA"].astype(float).values
    t0 = toa.min()
    mask = (toa >= t0) & (toa < t0 + 0.01)
    frame_df = df[mask].copy()
    if n_pulses and len(frame_df) > n_pulses:
        frame_df = frame_df.head(n_pulses)
    # 构造 native frame（模拟 main.py 的 _prepare_native_frame）
    frame_df["TOA"] = frame_df["TOA"].astype(float)  # 已是秒
    frame_df["CF"] = frame_df["CF"].astype(float)    # MHz
    frame_df["DOA"] = frame_df["DOA"].astype(float)
    frame_df["PW"] = frame_df["PW"].astype(float)    # μs
    frame_df["PA"] = frame_df["PA"].astype(float)
    frame_df["RadarID"] = df.loc[mask, "RadarID"].astype(int).values[:len(frame_df)]
    print(f"加载帧: {len(frame_df)} 脉冲（10ms 窗口）")
    return frame_df


def run_one_sort(frame_df, f_index=None, label=""):
    """跑一帧 Sort()，返回耗时。"""
    if f_index is None:
        f_index = [3, 4, 2]  # CF, PW, DOA 列索引（main.py 的默认）
    s_index = 0
    s_state = {
        "clusterNum": None, "mu": [], "Sigma": [], "ComponentProportion": [],
        "Index": [], "dataNum": None, "CHI_2": None, "CHI_1": None, "CHI": None,
        "SIL_2": None, "SIL_1": None, "SIL": None,
        "mu_DOA": [], "min_DOA": [], "max_DOA": [],
        "mu_RF": [], "min_RF": [], "max_RF": [],
        "mu_PW": [], "min_PW": [], "max_PW": [],
        "num": [],
    }
    clusters_num = max(1, int(frame_df["RadarID"].nunique()))
    history_stats = {}
    n_frames = 1
    arrays = {
        "clusters_m": np.zeros(n_frames), "CHI_m": np.zeros(n_frames),
        "SIL_m": np.zeros(n_frames), "Iterations_m": np.zeros(n_frames),
        "time_m": np.zeros(n_frames),
        "precision_m": np.zeros((n_frames, clusters_num + 1)),
        "recall_m": np.zeros((n_frames, clusters_num + 1)),
        "ARI_m": np.zeros(n_frames), "NMI_m": np.zeros(n_frames),
        "FMI_m": np.zeros(n_frames), "purity_m": np.zeros(n_frames),
    }

    t0 = time.time()
    try:
        labels = cas.Sort(
            0, frame_df, f_index, s_index, history_stats, s_state,
            arrays["clusters_m"], arrays["CHI_m"], arrays["SIL_m"],
            arrays["Iterations_m"], arrays["time_m"],
            arrays["precision_m"], arrays["recall_m"],
            arrays["ARI_m"], arrays["NMI_m"], arrays["FMI_m"], arrays["purity_m"],
            None,  # folder_path=None 不画图
        )
        elapsed = time.time() - t0
        print(f"  [{label}] Sort() 耗时: {elapsed:.3f}s，产生 {len(np.unique(labels))} 个簇")
        return elapsed
    except Exception as e:
        elapsed = time.time() - t0
        print(f"  [{label}] Sort() 失败（{elapsed:.3f}s）: {e}")
        return elapsed


def main():
    print("="*60)
    print("成电2 单帧性能剖析")
    print("="*60)

    # 测试 1：真实一帧（~5000 脉冲）
    frame = load_frame()
    n = len(frame)
    print(f"\n--- 测试 1：真实帧（{n} 脉冲）---")
    t1 = run_one_sort(frame, label=f"{n}脉冲")

    # 测试 2：估算 100 帧总耗时
    print(f"\n--- 测试 2：估算 100 帧总耗时 ---")
    print(f"  单帧 {t1:.3f}s × 100 帧 = {t1*100:.1f}s")
    print(f"  后端超时 1800s {'会超时' if t1*100 > 1800 else '不会超时'}")

    # 测试 3：不同脉冲数的 scaling
    print(f"\n--- 测试 3：脉冲数 vs 耗时（定位是否 O(n²)）---")
    for sub_n in [500, 1000, 2000, 3000]:
        if sub_n >= n:
            continue
        sub = frame.head(sub_n)
        run_one_sort(sub, label=f"{sub_n}脉冲")

    # 测试 4：peakclustering 内部瓶颈（pdist + squareform）
    print(f"\n--- 测试 4：距离矩阵计算耗时（pdist + squareform）---")
    from scipy.spatial.distance import pdist, squareform
    feature = frame.iloc[:, [3, 4, 2]]  # CF, PW, DOA
    min_f = feature.min()
    max_f = feature.max()
    norm_f = (feature - min_f) / (max_f - min_f)
    arr = norm_f.values

    t0 = time.time()
    dtt = pdist(arr, metric='euclidean')
    t_pdist = time.time() - t0
    print(f"  pdist({n}×3): {t_pdist:.3f}s，输出 {len(dtt)} 元素")

    t0 = time.time()
    dist = squareform(dtt, force='tomatrix')
    t_sq = time.time() - t0
    print(f"  squareform → {dist.shape}: {t_sq:.3f}s，{dist.nbytes/1e6:.1f}MB")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
