"""
Clique_Refine - 簇内二次细化 (ID+PA)
=====================================
原始MATLAB代码的Python转换。

功能：
    对已有Clique聚类结果的每个簇，使用ID(列1)和PA(列6)
    进行二次Clique聚类，进一步细分。

输入：
    data : ndarray
        第3列 DOA, 第4列 RF, 第5列 PW, 第8列 初始聚类标签
    refine_res : array_like
        用于二次聚类的网格分辨率

输出：
    data : ndarray
        第8列更新为细化后的标签
"""

import numpy as np
from .clique_main2 import Clique_main2


def Clique_Refine(data, refine_res):
    data = np.asarray(data)
    refine_res = np.asarray(refine_res, dtype=float)

    # 获取当前簇
    cluster_id = np.unique(data[:, 7])  # 第8列 (0-based: 7)
    cluster_id = cluster_id[cluster_id != 0]  # 去除噪声

    new_label_val = 1
    new_cluster = np.zeros(data.shape[0], dtype=int)

    # 遍历每个簇
    for cid in cluster_id:
        idx = data[:, 7] == cid
        cluster_data = data[idx]

        pulse_num = cluster_data.shape[0]

        # 小簇直接保留
        if pulse_num < 20:
            new_cluster[idx] = new_label_val
            new_label_val += 1
            continue

        # 二次Clique聚类: 使用ID(列1)和PA(列6)
        # MATLAB (1-based): factor_chosen=[1,6] → Python (0-based): [0,5]
        factor_chosen = [0, 5]
        sub_label = Clique_main2(
            cluster_data[:, factor_chosen],
            refine_res[factor_chosen],
            1,
            1,
            10
        )

        # 更新标签
        sub_id = np.unique(sub_label)
        sub_id = sub_id[sub_id != 0]

        if len(sub_id) == 0:
            new_cluster[idx] = new_label_val
            new_label_val += 1
        else:
            pos = np.where(idx)[0]
            for j in sub_id:
                sub_idx = sub_label == j
                new_cluster[pos[sub_idx]] = new_label_val
                new_label_val += 1

    # 写回
    data[:, 7] = new_cluster

    return data
