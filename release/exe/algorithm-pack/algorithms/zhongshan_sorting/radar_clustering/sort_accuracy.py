"""
SortAccuracy - 雷达脉冲分选准确率统计
=====================================
原始MATLAB代码的Python转换。

功能：
    基于真实标签和分选标签，使用按簇多数投票方式计算分选准确率。
    针对每个分选聚类簇，统计该簇内出现最多的真实标签作为该簇的认定标签，
    然后统计各簇中真实标签与认定标签一致的脉冲数，以此计算准确率。

输入：
    data : ndarray
        第1列 真实标签, 第8列 分选标签

输出：
    accuracy : float
        分选准确率
    confusion_matrix : ndarray (true_num × pred_num)
        匹配前混淆矩阵
    map_label : ndarray (pred_num × 2)
        分选标签到真实标签的映射 (分选标签, 认定真实标签)
"""

import numpy as np


def SortAccuracy(data):
    data = np.asarray(data)

    # 提取标签
    true_label = data[:, 0].astype(int)  # 第1列 (0-based: 0)
    pred_label = data[:, 7].astype(int)  # 第8列 (0-based: 7)

    # 去除噪声 (分选结果为0认为噪声)
    valid_idx = pred_label != 0
    true_label = true_label[valid_idx]
    pred_label = pred_label[valid_idx]

    if len(true_label) == 0:
        return 0.0, np.empty((0, 0)), np.empty((0, 2))

    # 类别
    true_class = np.unique(true_label)
    pred_class = np.unique(pred_label)

    true_num = len(true_class)
    pred_num = len(pred_class)

    # 构造混淆矩阵
    confusion_matrix = np.zeros((true_num, pred_num), dtype=int)

    for i in range(true_num):
        for j in range(pred_num):
            confusion_matrix[i, j] = np.sum(
                (true_label == true_class[i]) &
                (pred_label == pred_class[j])
            )

    # 按簇多数投票计算准确率
    # 每个分选簇中，出现最多的真实标签作为该簇的认定标签
    correct_num = 0
    map_label = np.zeros((pred_num, 2), dtype=int)

    for j, pred_cls in enumerate(pred_class):
        # 该簇中所有脉冲的真实标签
        cluster_true_labels = true_label[pred_label == pred_cls]

        # 多数投票：出现最多的真实标签
        counts = np.bincount(cluster_true_labels)
        majority_label = np.argmax(counts)

        # 正确数 = 该簇中真实标签等于多数标签的脉冲数
        correct_num += counts[majority_label]

        map_label[j] = [pred_cls, majority_label]

    accuracy = correct_num / len(true_label)

    return accuracy, confusion_matrix, map_label
