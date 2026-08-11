"""
ClusterFeatureStat - 簇特征统计
===============================
原始MATLAB代码的Python转换。

功能：
    统计data中各个聚类簇的DOA、RF、PW特征。

输入：
    data : ndarray
        第3列 DOA, 第4列 RF, 第5列 PW, 第8列 cluster label

输出：
    cluster_feature : ndarray (cluster_num × 12)
        每行为一个簇:
        第1列: cluster ID
        第2列: 脉冲数量
        第3列: DOA max
        第4列: DOA min
        第5列: DOA mean
        第6列: DOA variance
        第7列: PW max
        第8列: PW min
        第9列: PW median
        第10列: RF max
        第11列: RF min
        第12列: RF median
"""

import numpy as np


def ClusterFeatureStat(data):
    data = np.asarray(data)

    label = data[:, 7]  # 第8列 (0-based: 7)

    # 获取簇编号，去除噪声
    cluster_id = np.unique(label)
    cluster_id = cluster_id[cluster_id != 0]

    cluster_num = len(cluster_id)

    if cluster_num == 0:
        return np.empty((0, 12))

    cluster_feature = np.zeros((cluster_num, 12))

    for i, cid in enumerate(cluster_id):
        idx = label == cid
        cluster_data = data[idx]

        pulse_num = cluster_data.shape[0]

        # DOA统计 (第3列, 0-based: 2)
        doa = cluster_data[:, 2]
        doa_max = np.max(doa)
        doa_min = np.min(doa)
        doa_mean = np.mean(doa)
        doa_var = np.var(doa)

        # PW统计 (第5列, 0-based: 4)
        pw = cluster_data[:, 4]
        pw_max = np.max(pw)
        pw_min = np.min(pw)
        pw_median = np.median(pw)

        # RF统计 (第4列, 0-based: 3)
        rf = cluster_data[:, 3]
        rf_max = np.max(rf)
        rf_min = np.min(rf)
        rf_median = np.median(rf)

        cluster_feature[i] = [
            cid, pulse_num,
            doa_max, doa_min, doa_mean, doa_var,
            pw_max, pw_min, pw_median,
            rf_max, rf_min, rf_median
        ]

    return cluster_feature
