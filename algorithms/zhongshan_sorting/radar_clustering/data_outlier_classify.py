"""
data_outlier_classify - 基于DOC的噪声点再分类
=============================================
原始MATLAB代码的Python转换。

功能：
    对已标记为噪声(标签=0)的点，计算与各簇的DOC(置信度)，
    若最大DOC超过阈值则将该点重新分配到对应簇。

输入：
    data : ndarray
        第2列 TOA, 第3列 DOA, 第4列 RF, 第5列 PW, 第6列 PA, 第8列 聚类标签
    Tre_doc : float
        DOC阈值，默认0.75

输出：
    data : ndarray
        更新后的第8列标签
"""

import numpy as np


def data_outlier_classify(data, Tre_doc=0.75):
    data = np.asarray(data)

    # 1. 获取已有簇
    cluster_label = np.unique(data[:, 7])  # 第8列 (0-based: 7)
    cluster_label = cluster_label[cluster_label != 0]
    cluster_num = len(cluster_label)

    if cluster_num == 0:
        print("没有有效聚类结果")
        return data

    print(f"当前有效簇数量:{cluster_num}")

    # 2. 计算每个簇的时间范围
    time_range = np.zeros((cluster_num, 3))

    for i in range(cluster_num):
        idx = data[:, 7] == cluster_label[i]
        temp = data[idx].copy()

        # 按TOA排序
        temp = temp[temp[:, 1].argsort()]  # 第2列TOA

        # 起止时间
        time_range[i, 0] = temp[0, 1]  # start
        time_range[i, 1] = temp[-1, 1]  # end

        # DTOA尺度
        dtoa = np.diff(temp[:, 1])
        if len(dtoa) == 0:
            time_range[i, 2] = 10e-6  # 单脉冲簇
        else:
            time_range[i, 2] = max(np.percentile(dtoa, 90), 10e-6)

    # 3. 找到噪声点
    noise_idx = np.where(data[:, 7] == 0)[0]
    noise_num = len(noise_idx)

    if noise_num == 0:
        print("没有噪声点")
        return data

    print(f"待处理噪声点:{noise_num}")

    # 4. 噪声点DOC匹配
    noise_label = np.zeros(noise_num, dtype=int)

    for i in range(noise_num):
        idx = noise_idx[i]
        noise = data[idx]

        DOC_list = np.zeros(cluster_num)

        for j in range(cluster_num):
            # 时间窗口过滤
            if (noise[1] < time_range[j, 0] - time_range[j, 2] or
                    noise[1] > time_range[j, 1] + time_range[j, 2]):
                continue

            # DOC计算
            cluster_data = data[data[:, 7] == cluster_label[j]]
            DOC_list[j] = _noise_DOC(noise, cluster_data)

        # 最大DOC
        maxDOC = np.max(DOC_list)
        maxidx = np.argmax(DOC_list)

        if maxDOC >= Tre_doc:
            noise_label[i] = cluster_label[maxidx]

    # 5. 更新标签
    merge_num = 0
    for i in range(noise_num):
        if noise_label[i] > 0:
            data[noise_idx[i], 7] = noise_label[i]
            merge_num += 1

    print(f"重新吸收噪声点:{merge_num}")
    print(f"剩余噪声点:{noise_num - merge_num}")

    return data


def _noise_DOC(noise, cluster):
    """
    计算噪声点相对于某个簇的DOC(置信度)

    参数:
        noise: 单个噪声点数据
        cluster: 簇数据

    返回:
        DOC: 置信度值 (0~1)
    """
    # 参数索引 (MATLAB: [3,6,4,5] -> DOA, PA, RF, PW)
    # Python 0-based: [2,5,3,4]
    fac_idx = [2, 5, 3, 4]
    weight = [0.4, 0.2, 0.2, 0.2]

    fac = np.zeros((4, 2))
    for k in range(4):
        col_data = cluster[:, fac_idx[k]]
        fac[k, 0] = np.mean(col_data)
        fac[k, 1] = np.var(col_data)

    doc = np.zeros(4)
    for k in range(4):
        doc[k] = _doc_one(noise[fac_idx[k]], fac[k])

    DOC = np.sum(doc * np.array(weight))

    if np.isnan(DOC):
        DOC = 0

    return DOC


def _doc_one(x, fac):
    """
    单参数DOC计算

    参数:
        x: 噪声点的参数值
        fac: [mean, var] 簇的参数统计

    返回:
        doc: 单参数置信度
    """
    ratio = 0.05
    mean_val = fac[0]
    var_val = fac[1] if fac[1] != 0 else np.finfo(float).eps

    left = (1 - ratio) * mean_val
    right = (1 + ratio) * mean_val

    if left <= x <= right:
        doc = 1.0
    elif x < left:
        doc = np.exp(-(x - left) ** 2 / (2 * var_val))
    else:
        doc = np.exp(-(x - right) ** 2 / (2 * var_val))

    return doc
