"""
data_cluster_blending - 雷达脉冲簇合批(融合)
=============================================
原始MATLAB代码的Python转换。

功能：
    基于簇特征(TOA、DOA、RF、PW、PA等)对脉冲簇进行合并。
    构造簇关系图，将连通的簇合并为同一批。

输入：
    data : ndarray
        第2列 TOA(s), 第3列 DOA(deg), 第4列 RF(Hz),
        第5列 PW(s), 第6列 PA, 第8列 当前聚类标签

输出：
    data : ndarray
        第8列更新为合批后标签
"""

import numpy as np
from collections import defaultdict


def data_cluster_blending(data):
    data = np.asarray(data)

    # 1. 获取有效簇
    cluster_label = np.unique(data[:, 7])  # 第8列 (0-based: 7)
    cluster_label = cluster_label[cluster_label != 0]  # 去除噪声

    cluster_num = len(cluster_label)

    if cluster_num <= 1:
        return data

    #print(f"当前簇数量:{cluster_num}")

    # 2. 计算簇特征
    # feature: [TOA_start, TOA_end, DOA_mean, DOA_std, RF_median, PW_median, PA_mean, pulse_num, max_DTOA]
    feature = np.zeros((cluster_num, 9))

    for i in range(cluster_num):
        idx = data[:, 7] == cluster_label[i]
        temp = data[idx].copy()

        # 按TOA排序
        temp = temp[temp[:, 1].argsort()]  # 第2列TOA

        # TOA
        feature[i, 0] = temp[0, 1]  # TOA_start
        feature[i, 1] = temp[-1, 1]  # TOA_end

        # DOA
        feature[i, 2] = np.mean(temp[:, 2])  # DOA_mean
        feature[i, 3] = np.std(temp[:, 2])  # DOA_std

        # RF
        feature[i, 4] = np.median(temp[:, 3])  # RF_median

        # PW
        feature[i, 5] = np.median(temp[:, 4])  # PW_median

        # PA
        feature[i, 6] = np.mean(temp[:, 5])  # PA_mean

        # 数量
        feature[i, 7] = temp.shape[0]

        # 最大DTOA
        if temp.shape[0] > 1:
            dtoa = np.diff(temp[:, 1])
            feature[i, 8] = np.max(dtoa)

    # 3. 构造簇关系图 (使用邻接表)
    adj_list = defaultdict(set)

    for i in range(cluster_num - 1):
        for j in range(i + 1, cluster_num):
            if _cluster_relation(feature[i], feature[j]):
                adj_list[i].add(j)
                adj_list[j].add(i)

    # 4. 图连通合批 (BFS)
    new_label = np.zeros(data.shape[0], dtype=int)
    merged_flag = np.zeros(cluster_num, dtype=bool)
    label_new = 1

    visited = set()
    for i in range(cluster_num):
        if i in visited:
            continue

        # BFS找连通分量
        component = []
        queue = [i]
        visited.add(i)

        while queue:
            node = queue.pop(0)
            component.append(node)

            for neighbor in adj_list.get(node, set()):
                if neighbor not in visited:
                    visited.add(neighbor)
                    queue.append(neighbor)

        if len(component) > 0:
            # 标记
            for ci in component:
                merged_flag[ci] = True

            # 合并标签
            merge_label = cluster_label[component]

            # 数据位置标记
            idx_mask = np.isin(data[:, 7], merge_label)
            new_label[idx_mask] = label_new
            label_new += 1

    # 5. 未参与合并簇保持
    for i in range(cluster_num):
        if not merged_flag[i]:
            idx_mask = data[:, 7] == cluster_label[i]
            new_label[idx_mask] = label_new
            label_new += 1

    # 6. 标签连续化
    label_unique = np.unique(new_label)
    label_unique = label_unique[label_unique != 0]

    final_label = np.zeros_like(new_label)
    for i, lu in enumerate(label_unique):
        final_label[new_label == lu] = i + 1

    data[:, 7] = final_label

    valid_count = len(np.unique(final_label[final_label > 0]))
    #print(f"合批后簇数量:{valid_count}")

    return data


def _cluster_relation(f1, f2):
    """
    判断两个簇是否应该合并。

    参数:
        f1, f2: 长度为9的特征向量
            [TOA_start, TOA_end, DOA_mean, DOA_std, RF_median, PW_median, PA_mean, pulse_num, max_DTOA]

    返回:
        flag: bool, True表示可以合并
    """
    DOA_gate = 0.5
    RF_gate1 = 100e6  # 100MHz
    PW_gate1 = 4e-6
    RF_gate2 = 50e6
    PW_gate2 = 20e-6

    toa1_s, toa1_e = f1[0], f1[1]
    toa2_s, toa2_e = f2[0], f2[1]
    doa1, doa2 = f1[2], f2[2]
    rf1, rf2 = f1[4], f2[4]
    pw1, pw2 = f1[5], f2[5]

    # 条件1: DOA差≤0.5°, RF差≤100MHz, PW差≤4μs
    if (abs(doa1 - doa2) <= DOA_gate and
            abs(rf1 - rf2) <= RF_gate1 and
            abs(pw1 - pw2) <= PW_gate1):
        return True

    # 条件2: DOA差≤0.5°, RF差≤50MHz, PW差≤20μs
    if (abs(doa1 - doa2) <= DOA_gate and
            abs(rf1 - rf2) <= RF_gate2 and
            abs(pw1 - pw2) <= PW_gate2):
        return True

    # 时间连续辅助条件
    time_gap = min(abs(toa2_s - toa1_e), abs(toa1_s - toa2_e))
    if time_gap < 50e-3:  # 50ms
        if abs(doa1 - doa2) < 2 and abs(rf1 - rf2) < 100e6:
            return True

    return False
