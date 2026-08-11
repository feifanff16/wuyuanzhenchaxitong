"""
MergeCluster - 基于并查集的簇合并
==================================
原始MATLAB代码的Python转换。

功能：
    根据簇特征对相似簇进行合并，使用并查集(Union-Find)算法。

输入：
    data : ndarray
        第8列为当前簇标签
    cluster_feature : ndarray
        ClusterFeatureStat的输出

输出：
    data : ndarray
        更新后的簇标签
"""

import numpy as np


def MergeCluster(data, cluster_feature):
    data = np.asarray(data)
    cluster_num = cluster_feature.shape[0]

    if cluster_num <= 1:
        return data

    # 并查集
    parent = np.arange(cluster_num)

    def find_root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x, y):
        rx = find_root(x)
        ry = find_root(y)
        if rx != ry:
            parent[ry] = rx

    # 两两判断簇
    for i in range(cluster_num - 1):
        for j in range(i + 1, cluster_num):
            # DOA均值 (第5列, 0-based: 4)
            doa_i = cluster_feature[i, 4]
            doa_j = cluster_feature[j, 4]

            # RF中位数 (第12列, 0-based: 11)
            rf_i = cluster_feature[i, 11]
            rf_j = cluster_feature[j, 11]

            # PW中位数 (第9列, 0-based: 8)
            pw_i = cluster_feature[i, 8]
            pw_j = cluster_feature[j, 8]

            # 差值
            doa_diff = abs(doa_i - doa_j)
            rf_diff = abs(rf_i - rf_j)
            pw_diff = abs(pw_i - pw_j)

            # 规则1: DOA<=1°, RF<=100MHz, PW<=1μs
            rule1 = (doa_diff <= 1 and rf_diff <= 0.1e9 and pw_diff <= 1e-6)

            # 规则2: DOA<=1°, RF<=5MHz, PW<=10μs
            rule2 = (doa_diff <= 1 and rf_diff <= 5e6 and pw_diff <= 10e-6)

            if rule1 or rule2:
                union(i, j)

    # 重新生成标签
    new_label = -np.ones(cluster_num, dtype=int)
    label_count = 1

    for i in range(cluster_num):
        root = find_root(i)
        idx = np.where(new_label == root)[0]

        if len(idx) == 0:
            new_label[i] = label_count
            label_count += 1
        else:
            new_label[i] = new_label[idx[0]]

    # 更新data标签
    old_cluster_id = cluster_feature[:, 0].astype(int)

    for i in range(cluster_num):
        idx_mask = data[:, 7] == old_cluster_id[i]
        data[idx_mask, 7] = new_label[i]

    return data
