import numpy as np
import pandas as pd

from scipy.spatial.distance import pdist, squareform
from scipy.stats import zscore
import time
from datetime import datetime
import os
import math
import sys
from sklearn.mixture import GaussianMixture
from sklearn.mixture import BayesianGaussianMixture
from sklearn.exceptions import ConvergenceWarning
from sklearn.metrics import calinski_harabasz_score
from sklearn.cluster import KMeans
import cProfile
from sklearn.neighbors import LocalOutlierFactor
from sklearn.ensemble import IsolationForest
from sklearn.svm import OneClassSVM
from sklearn.metrics import silhouette_score
from sklearn.metrics import adjusted_rand_score, normalized_mutual_info_score, fowlkes_mallows_score, confusion_matrix, ConfusionMatrixDisplay
from collections import defaultdict
from sklearn.neighbors import NearestNeighbors
from sklearn.cluster import SpectralClustering
from sklearn.neighbors import KDTree
from numba import njit, prange

from itertools import product


def _safe_text(value, max_len=256):
    text = "" if value is None else str(value)
    if len(text) > max_len:
        raise ValueError("feature text is too long")
    return text


def _extract_numbers(value, max_len=256):
    """Extract bounded decimal numbers without regular expressions."""
    text = _safe_text(value, max_len)
    numbers = []
    token = []
    for ch in text:
        if ch.isdigit() or ch in ".+-":
            token.append(ch)
            continue
        if token:
            candidate = "".join(token).strip("+-")
            if candidate and candidate != ".":
                try:
                    numbers.append(float("".join(token)))
                except ValueError:
                    pass
            token = []
    if token:
        candidate = "".join(token).strip("+-")
        if candidate and candidate != ".":
            try:
                numbers.append(float("".join(token)))
            except ValueError:
                pass
    return numbers


def _extract_numbers_outside_parentheses(value, max_len=256):
    text = _safe_text(value, max_len)
    numbers = []
    token = []
    depth = 0
    for ch in text:
        if ch == "(":
            if token:
                try:
                    numbers.append(float("".join(token)))
                except ValueError:
                    pass
                token = []
            depth += 1
            continue
        if ch == ")":
            depth = max(0, depth - 1)
            continue
        if depth == 0 and (ch.isdigit() or ch in ".+-"):
            token.append(ch)
            continue
        if token:
            try:
                numbers.append(float("".join(token)))
            except ValueError:
                pass
            token = []
    if token:
        try:
            numbers.append(float("".join(token)))
        except ValueError:
            pass
    return numbers


def _bounded_cli_args(argv=None, max_args=8, max_len=4096):
    source = list(argv) if argv is not None else list(getattr(sys, "argv", [])[1:])
    if len(source) > max_args:
        raise ValueError("too many command line arguments")
    result = []
    for item in source:
        text = str(item)
        if len(text) > max_len:
            raise ValueError("command line argument is too long")
        result.append(text)
    return result

def my_color():
    PALETTE = [
        'B0C4DE', 'FF00FF', '1E90FF', 'FA8072', 'EEE8AA', 'FF1493', '7B68EE',
        'FFC0CB', '696969', '556B2F', 'CD853F', '000080', '32CD32', '7F007F',
        'B03060', '800000', '483D8B', '008000', '3CB371', '008B8B', 'FF0000',
        'FF8C00', 'FFD700', '00FF00', '9400D3', '00FA9A', 'DC143C', '00FFFF',
        '00BFFF', '0000FF', 'ADFF2F', 'DA70D6', '8A2BE2', 'A52A2A', 'DEB887',
        '5F9EA0', '7FFF00', 'D2691E', 'FF7F50', '6495ED', 'FFF8DC', 'DC143C',
        '00008B', '008B8B', 'B8860B', 'A9A9A9', '006400', 'BDB76B', '8B008B',
        '556B2F', 'FF8C00', '9932CC', '8B0000', 'E9967A', '8FBC8F', '483D8B',
        '2F4F4F', '00CED1', '9400D3', 'FF1493', '00BFFF', '696969', '1E90FF',
        'B22222', 'FFFAF0', '228B22', 'FF00FF', 'DCDCDC', 'F8F8FF', 'FFD700',
        'DAA520', '808080', '008000', '4B0082', 'FFFFF0', 'F0E68C', 'E6E6FA',
        'FFF0F5', '7CFC00', 'FFFACD', 'ADD8E6', 'F08080', 'E0FFFF', 'FAFAD2',
        'D3D3D3', '90EE90', 'FFB6C1', 'FFA07A', '20B2AA', '87CEFA', '778899',
        'B0E0E6', 'FFFFE0', '00FF00', '32CD32', 'FF00FF', '800000', '66CDAA',
        '0000CD', 'BA55D3', '9370DB', '3CB371', '7B68EE', '00FA9A', '48D1CC',
        'C71585', '191970', 'F5FFFA', 'FFE4E1', 'FFE4B5', 'FFDEAD', '000080',
        'FDF5E6', '808000', '6B8E23', 'FFA500', 'FF4500', 'DA70D6', 'EEE8AA',
        '98FB98', 'AFEEEE', 'DB7093', 'FFEFD5', 'FFDAB9', 'CD853F', 'FFC0CB',
        'DDA0DD', 'B0E0E6', '800080', 'FF0000', 'BC8F8F', '4169E1', '8B4513',
        'FA8072', 'F4A460', '2E8B57', 'FFF5EE', 'A0522D', 'C0C0C0', '87CEEB',
        '6A5ACD', '708090', 'FFFAFA', '00FF7F', '4682B4', 'D2B48C', '008080',
        'D8BFD8', 'FF6347', '40E0D0', 'EE82EE', 'F5DEB3', 'FFFFFF', 'F5F5F5',
        'FFFF00', '9ACD32'
    ]

    # 将十六进制颜色代码转换为归一化的 RGB 数组
    rgb_palette = np.zeros((len(PALETTE), 3))

    for i in range(len(PALETTE)):
        hex_code = PALETTE[i]

        # 将十六进制代码转换为 RGB
        red = int(hex_code[0:2], 16) / 255.0
        green = int(hex_code[2:4], 16) / 255.0
        blue = int(hex_code[4:6], 16) / 255.0

        rgb_palette[i, :] = np.array([red, green, blue])

    return rgb_palette

def purity_score(true_labels, pred_labels):
    # 统计每个预测簇中真实标签的分布
    cluster_to_true = defaultdict(list)
    for true, pred in zip(true_labels, pred_labels):
        cluster_to_true[pred].append(true)

    # 计算每个预测簇的纯度（多数类占比）
    purity = 0.0
    for cluster, true_members in cluster_to_true.items():
        if not true_members:
            continue
        majority = max(set(true_members), key=true_members.count)
        purity += true_members.count(majority)

    return purity / len(true_labels)

def read_file(file_path):
    """
    读取文件并返回 DataFrame
    支持 .txt（制表符分隔）和 .csv 文件
    """
    # 获取文件扩展名
    file_extension = os.path.splitext(file_path)[1].lower()

    # 根据文件扩展名选择读取方法
    if file_extension == '.csv':
        # 读取以分号分隔的 .csv 文件
        df = pd.read_csv(file_path, sep=',')
    elif file_extension == '.xlsx':
        # 读取 .xlsx 文件
        df = pd.read_excel(file_path)
    else:
        raise ValueError("不支持的文件格式，仅支持 .txt 和 .xlsx 文件")

    return df

def extract_true_labels_info(dataset):
    # 提取真实标签的特征均值
    true_label_means = {}
    for index, row in dataset.iterrows():
        true_label_mean = {}
        true_label_mean['DOA'] = row['DOA']
        if row['CF_Modulation'] == 6:
            feature_array = _extract_numbers_outside_parentheses(row['CF(GHz)'])
            true_label_mean['CF'] = feature_array
        elif row['CF_Modulation'] == 2:
            features = _extract_numbers(row['CF(GHz)'])
            if len(features) < 2:
                raise ValueError(f"CF range format is invalid: {row['CF(GHz)']}")
            feature_low = float(features[0])
            feature_high = float(features[1])
            true_label_mean['CF'] = (feature_low + feature_high) / 2
        elif row['CF_Modulation'] == 7:
            paras = _extract_numbers(row['CF(GHz)'])
            if len(paras) < 3:
                raise ValueError(f"CF modulation parameters are invalid: {row['CF(GHz)']}")
            CF_start = float(paras[0])
            slope = float(paras[1])
            increment_num = float(paras[2])
            true_label_mean['CF'] = (CF_start + CF_start + slope * increment_num) / 2
        elif isinstance(row['CF(GHz)'], str):
            numbers = _extract_numbers(row['CF(GHz)'])
            if not numbers:
                raise ValueError(f"CF value is invalid: {row['CF(GHz)']}")
            true_label_mean['CF'] = float(numbers[0])
        else:
            true_label_mean['CF'] = row['CF(GHz)']
        if row['PW_Modulation'] == 6:
            feature_array = _extract_numbers_outside_parentheses(row['PW(us)'])
            true_label_mean['PW'] = feature_array
        elif row['PW_Modulation'] == 2:
            features = _extract_numbers(row['PW(us)'])
            if len(features) < 2:
                raise ValueError(f"PW range format is invalid: {row['PW(us)']}")
            feature_low = float(features[0])
            feature_high= float(features[1])
            true_label_mean['PW'] = (feature_low + feature_high) / 2
        elif isinstance(row['PW(us)'], str):
            numbers = _extract_numbers(row['PW(us)'])
            if not numbers:
                raise ValueError(f"PW value is invalid: {row['PW(us)']}")
            true_label_mean['PW'] = float(numbers[0])
        else:
            true_label_mean['PW'] = row['PW(us)']
        true_label_means[index + 1] = true_label_mean
    return true_label_means


def plot_frame_confusion_matrix(true_labels, pred_labels, frame, folder_path):
    """
    绘制单帧聚类结果的混淆矩阵并保存到文件。

    参数:
    - true_labels: array-like, 真实标签（RadarID）
    - pred_labels: array-like, 预测标签（聚类结果映射后的标签）
    - frame: int, 当前帧编号
    - folder_path: str, 保存路径
    """
    import matplotlib.pyplot as plt

    _safe_matplotlib_font(plt)

    true_arr = np.array(true_labels)
    pred_arr = np.array(pred_labels)

    true_classes = sorted(np.unique(true_arr))
    pred_classes = sorted(np.unique(pred_arr))
    all_classes = sorted(set(true_classes) | set(pred_classes))

    cm = confusion_matrix(true_arr, pred_arr, labels=all_classes)

    fig, ax = plt.subplots(figsize=(max(6, len(all_classes)), max(5, len(all_classes) - 1)))
    disp = ConfusionMatrixDisplay(confusion_matrix=cm, display_labels=all_classes)
    disp.plot(ax=ax, colorbar=True, cmap='Blues', values_format='d')
    ax.set_title(f'Confusion Matrix - Frame {frame}')
    ax.set_xlabel('Predicted Label (Cluster ID)')
    ax.set_ylabel('True Label (RadarID)')
    plt.tight_layout()

    save_path = os.path.join(folder_path, f'confusion_matrix_frame_{frame}.png')
    plt.savefig(save_path, dpi=100)
    plt.close()


# def Sort(frame, dataFrame, fIndex, sIndex, dataset, true_label_means, extra_label_means, history_stats, S, clusters_m, CHI_m, SIL_m, Iterations_m, time_m, prescion, recall, ARI_m, NMI_m, FMI_m, purity_m, folder_path):
def Sort(frame, dataFrame, fIndex, sIndex, history_stats, S, clusters_m, CHI_m, SIL_m, Iterations_m, time_m, prescion, recall, ARI_m, NMI_m, FMI_m, purity_m, folder_path):
    # 提取聚类特征和类别正确标签
    feature = dataFrame.iloc[:, fIndex]
    # 特征数据归一化处理(min-max归一化)
    min_feature = feature.min()
    max_feature = feature.max()
    norm_feature = (feature - min_feature) / (max_feature - min_feature)
    label = dataFrame.iloc[:, sIndex]

    # 聚类
    tstart_modified = time.time()
    clusterNum, sortedIndex = DSort(norm_feature, 3, 3, 0)

    # 更新先验信息
    S, sortedIndex, CHI, SIL = getS(feature, sortedIndex, S, clusterNum)
    if clusterNum != 1:
        # clusterNum, sortedIndex = frameAssociate_inner(feature, sortedIndex, clusterNum, S)
        clusterNum, sortedIndex = merge_clusters(norm_feature, sortedIndex, clusterNum, S)
        sortedIndex = label_remap(sortedIndex)
        sortedIndex = sortedIndex.astype(int)
        S, sortedIndex, CHI, SIL = getS(feature, sortedIndex, S)

    tend_modified = time.time() - tstart_modified
    time_m[frame] = tend_modified

    true_num = prescion.shape[1]-1

    # sortedIndex_new = map_predicted_to_true_labels(true_label_means, extra_label_means, sortedIndex, S)
    sortedIndex_new, history_stats = map_and_update_labels(history_stats, sortedIndex, S)
    clusters_m[frame] = clusterNum
    CHI_m[frame] = CHI
    SIL_m[frame] = SIL

    # （2）[可选] 绘制聚类结果分布
    title = f'Sorting Result of ADPC(frame-{frame})'
    customed_color = 1
    # clustersplot(sortedIndex_new, dataFrame.iloc[:, fIndex], folder_path + "/" + title, customed_color)
    # clustersplot(sortedIndex, dataFrame.iloc[:, fIndex], folder_path + "/" + title, customed_color)

    # （3）计算评价指标
    ari = adjusted_rand_score(label, sortedIndex_new)
    nmi = normalized_mutual_info_score(label, sortedIndex_new)
    fmi = fowlkes_mallows_score(label, sortedIndex_new)
    purity = purity_score(label, sortedIndex_new)
    ARI_m[frame] = ari
    FMI_m[frame] = fmi
    NMI_m[frame] = nmi
    purity_m[frame] = purity

    # （4）绘制每一帧的聚类结果混淆矩阵
    if folder_path is not None:
        plot_frame_confusion_matrix(label.values, sortedIndex_new, frame, folder_path)

    return sortedIndex_new
    # return sortedIndex

def DSort(dataSubset, AIndex, delta, isPlot):
    """
    利用聚类，AIndex传给peakclustering用作表示百分比，isPlot表示要绘制分选结果
    其中dataSubset是时间帧数据的子集（只含三维特征对应列）
    """
    # 原始特征标准化处理
    # dataSubset = dataMerge(dataSubset, dataSubset.shape[1])  # 假设dataMerge函数存在

    # 聚类
    sortedIndex = peakclustering(dataSubset, AIndex, delta)  # 不关心第1个返回值
    sortedIndex = sortedIndex.flatten()

    # 整理聚类结果
    sortedIndexs = np.unique(sortedIndex)
    clusterNum = 0
    for i in range(len(sortedIndexs)):
        if sortedIndexs[i] >= 0:
            clusterNum += 1

    # 画出总聚类结果
    if isPlot:
        clustersplot(sortedIndex, dataSubset)

    dataSubset = np.hstack((dataSubset, sortedIndex.reshape(-1, 1)))

    return clusterNum, sortedIndex

def peakclustering(xx, percent, delta):
    col_max = xx.shape[0]
    # pdist方案
    if xx.ndim == 1:
        dtt = pdist(xx.reshape(-1, 1), metric='euclidean')
    else:
        dtt = pdist(xx, metric='euclidean')
    dist = squareform(dtt, force='tomatrix')

    N = dist.shape[0]
    # if N >= 10000:
    if N >= 5000:
        Re = round(N / 5000)
        dtt_sample = np.zeros(round(N / Re) - 1)
        for i in range(1, round(N / Re)-1):
            dtt_sample[i] = dtt[i * Re]
        sort_dist = np.sort(dtt_sample)
        # radius = sort_dist[round(round(sort_dist.shape[0] * percent / 100) + 1)]
        radius = sort_dist[round(round(sort_dist.shape[0] * percent / 100))]
    else:
        sort_dist = np.sort(dtt)
        radius = sort_dist[round(round(sort_dist.shape[0] * percent / 100))]

    density = compute_density(dist, radius)

    sort_index = np.argsort(density)[::-1]

    d_dist, d_dist_index = compute_d_dist(sort_index, dist)

    clust_label = np.zeros(col_max) - 1
    dist_index = np.argsort(d_dist)[::-1]

    centers = iden_centroid(density, d_dist, dist) # iden_centroid版本
    clust_num = len(centers)
    # clust_num = Parzen_fit(d_dist, density, delta) # Parzen_fit版本

    if clust_num == 0:
        clust_label[:] = 1
    else:
        # for i in range(clust_num): # Parzen_fit版本
        #     clust_label[dist_index[i]] = i+1
        for i in range(clust_num): # iden_centroid版本
            clust_label[centers[i]] = i + 1

        for i in range(1, col_max):
            if clust_label[sort_index[i]] == -1:
                clust_label[sort_index.astype(int)[i]] = clust_label[d_dist_index.astype(int)[sort_index.astype(int)[i]]]

    return clust_label

def merge_clusters(feature, sortedIndex, clusterNum, S):
    """
    合并聚类类别函数。

    参数:
    - dataFrame: DataFrame, 包含样本点的特征数据，列名为 ['CF', 'PW', 'DOA']。
    - sortedIndex: ndarray, 每个样本点的类别标签。
    - clusterNum: int, 当前聚类数量。
    - S: dict, 包含每个类别的均值信息，键为 'mu_RF', 'mu_PW', 'mu_DOA'。

    返回:
    - clusterNum_new: int, 合并后的聚类数量。
    - sortedIndex_new: ndarray, 合并后的类别标签。
    """
    # 定义特征维度阈值
    CF_THRESHOLD = 1000
    PW_THRESHOLD = 0.05
    DOA_THRESHOLD = 1.5

    # 获取每个类别的均值和边界信息
    mu_CF = S["mu_RF"]  # 假设 'mu_RF' 对应 CF 维度
    mu_PW = S["mu_PW"]
    mu_DOA = S["mu_DOA"]
    min_CF = S["min_RF"]
    max_CF = S["max_RF"]
    min_PW = S["min_PW"]
    max_PW = S["max_PW"]
    min_DOA = S["min_DOA"]
    max_DOA = S["max_DOA"]

    # 初始化合并标记
    merged = np.zeros(clusterNum, dtype=bool)  # 标记是否已合并
    sortedIndex_new = sortedIndex.copy()  # 复制一份类别标签

    # 遍历所有类别对，寻找需要合并的类别
    for i in range(clusterNum):
        # if merged[i]:  # 如果当前类别已合并，跳过
        #     continue

        to_merge = [i]  # 初始化待合并类别列表

        for j in range(i + 1, clusterNum):
            # if merged[j]:  # 如果目标类别已合并，跳过
            #     continue

            # 计算两个类别在三个维度上的均值差异
            delta_CF = abs(mu_CF[i] - mu_CF[j])
            delta_PW = abs(mu_PW[i] - mu_PW[j])
            delta_DOA = abs(mu_DOA[i] - mu_DOA[j])

            # 判断是否满足合并条件：两个维度高度相似，另一个维度差异明显
            # if ((delta_CF < CF_THRESHOLD and delta_PW < PW_THRESHOLD) or  # CF 和 PW 相似，DOA 不相似
            #     (delta_CF < CF_THRESHOLD and delta_DOA < DOA_THRESHOLD) or  # CF 和 DOA 相似，PW 不相似
            #     (delta_PW < PW_THRESHOLD and delta_DOA < DOA_THRESHOLD)):    # PW 和 DOA 相似，CF 不相似
            #     to_merge.append(j)  # 将目标类别加入待合并列表
            if delta_CF < CF_THRESHOLD and delta_PW < PW_THRESHOLD and delta_DOA < DOA_THRESHOLD:    # PW 和 DOA 相似，CF 不相似
                to_merge.append(j)  # 将目标类别加入待合并列表
            # # 判断是否满足合并条件：两个维度高度相似，另一个维度满足边界距离条件
            # if ((delta_CF < CF_THRESHOLD and delta_DOA < DOA_THRESHOLD and check_boundary_distance(mu_PW[i], mu_PW[j], min_PW[i], max_PW[i], min_PW[j], max_PW[j])) or  # CF 和 DOA 相似，PW 满足边界距离条件
            #     (delta_PW < PW_THRESHOLD and delta_DOA < DOA_THRESHOLD and check_boundary_distance(mu_CF[i], mu_CF[j], min_CF[i], max_CF[i], min_CF[j], max_CF[j]))):    # PW 和 DOA 相似，CF 满足边界距离条件
            #     to_merge.append(j)  # 将目标类别加入待合并列表

        # 如果找到需要合并的类别
        if len(to_merge) > 1:
            # 将所有待合并类别的样本点标记为新的类别
            new_label = to_merge[0] + 1  # 以第一个类别作为新类别的标签
            for label in to_merge:
                sortedIndex_new[sortedIndex == label + 1] = new_label
                merged[label] = True  # 标记为已合并

    # 更新聚类数量
    clusterNum_new = len(np.unique(sortedIndex_new))

    return clusterNum_new, sortedIndex_new

def getS(data, sortedIndex, S, *varargin):
    S['dataNum'] = data.shape[0]
    if len(varargin) == 1: # 对于ADPC聚类分选，每次都更新, 聚类中心数量
        clusterNum = varargin[0]
        S['clusterNum'] = clusterNum

    sortedIndexs = np.unique(sortedIndex)
    clusterNum = len(sortedIndexs)
    S['clusterNum'] = clusterNum
    S['mu'] = np.zeros((S['clusterNum'], data.shape[1]))
    S['Sigma'] = np.zeros((S['clusterNum'], data.shape[1], data.shape[1]))
    S['ComponentProportion'] = np.zeros(S['clusterNum'])
    S['Index'] = np.zeros(clusterNum)
    S['mu_DOA'] = np.zeros(clusterNum)
    S['mu_RF'] = np.zeros(clusterNum)
    S['mu_PW'] = np.zeros(clusterNum)
    S['max_RF'] = np.zeros(clusterNum)
    S['min_RF'] = np.zeros(clusterNum)
    S['max_PW'] = np.zeros(clusterNum)
    S['min_PW'] = np.zeros(clusterNum)
    S['max_DOA'] = np.zeros(clusterNum)
    S['min_DOA'] = np.zeros(clusterNum)
    S['num'] = np.zeros(clusterNum)
    S["Index"] = sortedIndexs

    # norm_data = dataMerge(data, data.shape[1])

    for i in range(1, S["clusterNum"] + 1):
        dataCluster = data[sortedIndex == sortedIndexs[i - 1]]
        # norm_dataCluster = norm_data[sortedIndex == sortedIndexs[i - 1], :]

        S["mu_DOA"][i - 1] = dataCluster.iloc[:,2].mean()
        S["mu_RF"][i - 1] = dataCluster.iloc[:,0].mean()
        S["mu_PW"][i - 1] = dataCluster.iloc[:,1].mean()
        # S["num"][i - 1] = dataCluster.shape[0]
        S["num"][i - 1] = len(dataCluster)

        S["max_RF"][i - 1] = dataCluster.iloc[:, 0].max()
        S["min_RF"][i - 1] = dataCluster.iloc[:, 0].min()
        S["max_PW"][i - 1] = dataCluster.iloc[:, 1].max()
        S["min_PW"][i - 1] = dataCluster.iloc[:, 1].min()
        S["max_DOA"][i - 1] = dataCluster.iloc[:, 2].max()
        S["min_DOA"][i - 1] = dataCluster.iloc[:, 2].min()

        # S["mu"][i - 1, :] = np.mean(norm_dataCluster, axis=0)
        S["mu"][i - 1, :] = dataCluster.mean().values
        M = len(dataCluster)
        if M == 1:
            # SubMean = norm_dataCluster - S["mu"][i - 1, :]
            # SubMean = dataCluster - S["mu"][i - 1]
            SubMean = dataCluster.values - S["mu"][i - 1]
            S["Sigma"][i-1, :, :] = np.dot(SubMean.T, SubMean) / M
        else:
            cov_matrix = np.cov(dataCluster.values, rowvar=False)
            if cov_matrix.shape[0] != 1:
                S["Sigma"][i-1, :, :] = cov_matrix
            else:
                S["Sigma"][i-1, :, :] = np.zeros((M, M)) + cov_matrix

        S["ComponentProportion"][i - 1] = len(dataCluster) / len(sortedIndex)

    if S["clusterNum"] < len(S["ComponentProportion"]):
        S["mu"] = S["mu"][:S["clusterNum"], :]
        S["Sigma"] = S["Sigma"][S["clusterNum"], :, :]
        S["ComponentProportion"] = S["ComponentProportion"][:S["clusterNum"]]

    feature_array = np.array(data)
    sortedIndex_array = np.array(sortedIndex)
    SIL = 0 # 不再计算
    if clusterNum != 1:
        CHI = calinski_harabasz_score(feature_array, sortedIndex_array)
        S["CHI"] = CHI
        # SIL = silhouette_score(data, sortedIndex, metric='euclidean')
        # S["SIL"] = SIL
    else:
        CHI = S["CHI_1"]
        S["CHI"] = CHI
        # SIL = S["SIL_1"]
        # S["SIL"] = SIL

    return S, sortedIndex, CHI, SIL

def label_remap(sortedIndex):
    sortedIndex = sortedIndex + 1e-4
    sortedIndexs = np.unique(sortedIndex)
    for i in range(len(sortedIndexs)):
        sortedIndex[sortedIndex == sortedIndexs[i]] = i + 1
    return sortedIndex

def map_and_update_labels(history_stats, current_labels, current_S):
    """
    将当前时间片的聚类结果与历史统计信息匹配，并更新历史统计信息

    参数:
    - history_stats: dict, 历史类别统计信息
    - current_labels: ndarray, 当前时间片的预测标签
    - current_S: dict, 当前时间片的统计信息

    返回:
    - mapped_labels: ndarray, 映射后的标签
    - updated_history_stats: dict, 更新后的历史统计信息
    """
    thresholds_CF = 1000
    thresholds_PW = 0.05
    thresholds_DOA = 1.5

    # 提取当前时间片的类别统计信息
    predict_labels = np.unique(current_labels)
    current_stats = {
        pred_label: {
            'CF': current_S['mu_RF'][idx],  # 使用 idx 而不是 pred_label - 1
            'PW': current_S['mu_PW'][idx],
            'DOA': current_S['mu_DOA'][idx],
            'num': current_S['num'][idx]
        }
        for idx, pred_label in enumerate(predict_labels)  # 使用 enumerate 获取索引
    }

    # 初始化映射后的标签
    mapped_labels = current_labels.copy()

    # 首先尝试将当前类别与历史类别匹配
    mapped_labels, pred_labels_used = match_by_thresholds(
        history_stats, current_stats, current_labels,
        thresholds_CF, thresholds_PW, thresholds_DOA, mapped_labels
    )

    # 确定新类别的起始编号
    if not history_stats:
        new_label_counter = 1
    else:
        new_label_counter = max(history_stats.keys()) + 1

    # 对于未匹配的类别，分配新编号
    for curr_label in current_stats.keys():
        if not pred_labels_used[curr_label]:
            # 将当前类别映射为新编号
            mapped_labels[current_labels == curr_label] = new_label_counter

            # 添加一个条目描述当前类别
            history_stats[new_label_counter] = {
                'CF': current_stats[curr_label]['CF'],
                'PW': current_stats[curr_label]['PW'],
                'DOA': current_stats[curr_label]['DOA'],
                'num': current_stats[curr_label]['num']
            }
            new_label_counter += 1

    return mapped_labels, history_stats

def match_by_thresholds(history_stats, current_stats, current_labels, thresholds_CF, thresholds_PW, thresholds_DOA,
                        mapped_labels):
    """
    基于阈值将当前时间片的类别与历史统计信息匹配

    参数:
    - history_stats: dict, 历史类别统计信息
    - current_stats: dict, 当前时间片类别统计信息
    - current_labels: ndarray, 当前时间片的预测标签
    - thresholds: 各维度的阈值
    - mapped_labels: ndarray, 映射后的标签

    返回:
    - 更新后的 mapped_labels 和 pred_labels_used
    """
    pred_labels_used = {pred_label: False for pred_label in current_stats.keys()}

    # 遍历每个历史类别
    for hist_label, hist_mean in history_stats.items():
        # 获取 CF 和 PW 的特征值列表
        cf_values = hist_mean['CF'] if isinstance(hist_mean['CF'], list) else [hist_mean['CF']]
        pw_values = hist_mean['PW'] if isinstance(hist_mean['PW'], list) else [hist_mean['PW']]

        # 生成所有可能的 CF 和 PW 组合
        feature_combinations = list(product(cf_values, pw_values))

        # 尝试为每个组合找到一个匹配的当前类别
        matched_current_labels = []
        for cf_value, pw_value in feature_combinations:
            # 遍历当前时间片的类别
            for curr_label, curr_mean in current_stats.items():
                if pred_labels_used[curr_label]:
                    continue  # 跳过已经分配的类别

                delta_CF = abs(curr_mean['CF'] - cf_value)
                delta_PW = abs(curr_mean['PW'] - pw_value)
                delta_DOA = abs(curr_mean['DOA'] - hist_mean['DOA'])

                # 检查是否满足所有维度的阈值条件
                if (delta_CF < thresholds_CF and
                        delta_PW < thresholds_PW and
                        delta_DOA < thresholds_DOA):
                    # 匹配成功，将该类别标记为已使用
                    pred_labels_used[curr_label] = True
                    matched_current_labels.append(curr_label)
                    break  # 找到一个匹配后退出当前循环

        # 如果所有组合都找到了对应的类别，则更新映射
        if len(matched_current_labels) == len(feature_combinations):
            for curr_label in matched_current_labels:
                # 更新历史类别相关的统计信息
                num = current_stats[curr_label]['num']
                rate = num / (history_stats[hist_label]['num'] + num)
                history_stats[hist_label]['num'] += num
                # 加权更新特征均值
                history_stats[hist_label]['CF'] = history_stats[hist_label]['CF'] * (1 - rate) + current_stats[curr_label]['CF'] * rate
                history_stats[hist_label]['PW'] = history_stats[hist_label]['PW'] * (1 - rate) + current_stats[curr_label]['PW'] * rate
                history_stats[hist_label]['DOA'] = history_stats[hist_label]['DOA'] * (1 - rate) + current_stats[curr_label]['DOA'] * rate

                # 将当前时间片的类别标签与历史类别同步
                mapped_labels[current_labels == curr_label] = hist_label

    return mapped_labels, pred_labels_used

@njit
def compute_density(dist, radius):
    n = dist.shape[0]
    density = np.zeros(n)
    for i in range(n):
        s = 0.0
        for j in range(n):
            if i != j:
                s += np.exp(-1.0 * (dist[i, j] / radius) ** 2)
        density[i] = s
    return density

@njit
def compute_d_dist(sort_index, dist):
    col_max = len(sort_index)
    d_dist = np.zeros(col_max)
    d_dist_index = np.zeros(col_max)

    d_dist[sort_index[0]] = -1.0
    d_dist_index[sort_index[0]] = 0

    for i in range(1, col_max):
        indices = sort_index[:i]
        current_idx = sort_index[i]
        min_val = np.inf
        min_idx = -1
        for j in range(len(indices)):
            val = dist[indices[j], current_idx]
            if val < min_val:
                min_val = val
                min_idx = indices[j]
        d_dist[current_idx] = min_val
        d_dist_index[current_idx] = min_idx

    d_dist[sort_index[0]] = np.max(d_dist)
    return d_dist, d_dist_index

def Parzen_fit(d_dist, density, delta):
    clust_num = 0
    dist_index = np.argsort(d_dist)[::-1]
    n = density.shape[0]
    potential = density
    distance = d_dist

    # 过滤掉无效的距离值
    valid_indices = distance != np.inf
    d = distance[valid_indices]
    p = potential[valid_indices]

    a = 0.5 * np.std(p)
    b = 0.5 * np.std(d)

    for i in range(n):
        if distance[dist_index[i]] == np.inf:
            clust_num += 1
            distance[dist_index[i]] = 0
        else:
            p_value = potential[dist_index[i]]
            # 计算q, e, v
            diff_p = (potential - p_value) / a
            exp_term = np.exp(-0.5 * diff_p ** 2)
            q = np.sum(exp_term[valid_indices & (potential != p_value)])
            e = np.sum(distance[valid_indices & (potential != p_value)] * exp_term[valid_indices & (potential != p_value)]) / q
            v = np.sqrt(np.sum((b ** 2 + (distance[valid_indices & (potential != p_value)] - e) ** 2) * exp_term[valid_indices & (potential != p_value)]) / q)

            # 判断是否为聚类中心
            threshold = e + delta * v
            if distance[dist_index[i]] > threshold:
                clust_num += 1
                distance[dist_index[i]] = e
            else:
                break

    return clust_num


def iden_centroid(density, d_dist, dist):
    col_max = len(density)
    # 计算修正局部密度
    density = density * d_dist

    sort_index = np.argsort(density)[::-1]

    d_dist, d_dist_index = compute_d_dist(sort_index, dist)

    # 密度归一化（为了应用DBSCAN）
    den_min = min(density)
    den_max = max(density)
    density = [(x - den_min) / (den_max - den_min) for x in density]

    # title = f'Graph-gamma_mod-ADPC.png'
    # printRhoDelta(density, d_dist, title)  # print clustering decision graph

    centers = iden_centroid_DBSCAN(density, d_dist)
    return centers

def iden_centroid_DBSCAN(density, d_dist):
    # 非调用sklearn的DBSCAN，只进行异常值检测，采用KD树实现核心逻辑
    points = np.ascontiguousarray(np.column_stack((density, d_dist)))

    # 构建KD树加速范围查询
    tree = KDTree(points, leaf_size=30)
    # 查询每个点的eps邻域内的点数(包含自身)
    counts = tree.query_radius(points, r=0.05, count_only=True)
    # 孤立点判断: 邻域内点数 < min_samples
    centers = np.where(counts < 5)[0]

    return centers

def _safe_matplotlib_font(plt_module) -> None:
    """Configure matplotlib Chinese font without blocking if unavailable."""
    try:
        plt_module.rcParams['font.sans-serif'] = ['SimHei']
        plt_module.rcParams['axes.unicode_minus'] = False
    except Exception:
        pass


def _hsv_to_rgb(hue: float, saturation: float, value: float):
    """Pure-Python HSV→RGB conversion (avoids matplotlib.colors dependency)."""
    h = hue * 6.0
    c = value * saturation
    x = c * (1.0 - abs(h % 2.0 - 1.0))
    m = value - c
    h_i = int(h) % 6
    if h_i == 0:
        r, g, b = c, x, 0.0
    elif h_i == 1:
        r, g, b = x, c, 0.0
    elif h_i == 2:
        r, g, b = 0.0, c, x
    elif h_i == 3:
        r, g, b = 0.0, x, c
    elif h_i == 4:
        r, g, b = x, 0.0, c
    else:
        r, g, b = c, 0.0, x
    return (r + m, g + m, b + m)


def clustersplot(sortedIndex, data3, *args):
    import matplotlib.pyplot as plt

    _safe_matplotlib_font(plt)
    formatted_title = None
    color_map = None
    if len(args) == 2:
        formatted_title = args[0]
        if args[1] == 1:
            color_map = my_color()

    column_names = data3.columns.tolist()

    fig = plt.figure()
    ax = fig.add_subplot(111, projection='3d')

    sortedIndexs = np.unique(sortedIndex)
    for i in range(len(sortedIndexs)):
        idx = sortedIndex == sortedIndexs[i]
        sortedData = data3[idx]

        if sortedIndexs[i] == -1:
            ax.scatter(sortedData[column_names[0]], sortedData[column_names[1]], sortedData[column_names[2]], marker='.', color='k')
        elif color_map is not None:
            ax.scatter(sortedData[column_names[0]], sortedData[column_names[1]], sortedData[column_names[2]], marker='.',
                       color=color_map[int(sortedIndexs[i]), :])
        else:
            color = random_high_contrast_color()
            ax.scatter(sortedData[column_names[0]], sortedData[column_names[1]], sortedData[column_names[2]], marker='.', color=color)
    ax.set_xlabel('CF')
    ax.set_ylabel('PW')
    ax.set_zlabel('DOA')

    if formatted_title is not None:
        plt.title(formatted_title)
        plot_filename = f"{formatted_title}.png"
        # plot_filepath = os.path.join(subdirectory_path, plot_filename)
        plt.savefig(plot_filename)
        plt.close()
    else:
        plt.show()

def random_high_contrast_color():
    # 生成随机的 HSV 值
    hue = np.random.rand()  # 随机色相
    saturation = np.random.uniform(0.5, 1)  # 较高的饱和度
    value = np.random.uniform(0.5, 1)  # 较高的亮度
    # 将 HSV 转换为 RGB
    rgb_color = _hsv_to_rgb(hue, saturation, value)
    return rgb_color

def makedir(file_name):
    folder_path = os.path.join(os.getcwd(), file_name)
    os.makedirs(folder_path, exist_ok=True)
    return folder_path

def run(file_path: str | None = None):
    """Standalone test entry point (not used by the platform).

    Parameters
    ----------
    file_path : str, optional
        Path to the input CSV.  Falls back to a default relative path
        if not provided.
    """
    start_time = time.time()
    if file_path is None:
        file_path = os.path.join(os.path.dirname(__file__), "PDW_receiver.csv")
    testData = read_file(file_path)


    # 初始化参数
    fIndex = [3, 4, 2]  # 分选特征索引
    isCompare = 1  # 是否显示正确分选结果
    # sIndex = 7  # 正确分选结果索引
    sIndex = 0  # 正确分选结果索引
    isEvaluate = 1  # 是否评价分选结果
    isPlot = 0  # 是否绘制分选结果
    column_names = testData.columns.tolist()

    # 逐帧读入
    # frameTime = 0.02  # 帧长度,单位是s
    frameTime = 0.01  # 帧长度,单位是s
    startIndex = 1  # 分选编号
    tStart = testData.iloc[0][column_names[1]]  # 接收开始时间
    tEnd = testData.iloc[-1][column_names[1]]  # 接收结束时间
    frameNum = int(np.ceil((tEnd - tStart) / frameTime))  # 总帧数

    # 使用的先验信息
    S = {
        'clusterNum': None, 'mu': [], 'Sigma': [], 'ComponentProportion': [],
        'Index': [], 'dataNum': None, 'CHI_2': None, 'CHI_1': None, 'CHI': None,
        'SIL_2': None, 'SIL_1': None, 'SIL': None,
        'mu_DOA': [], 'min_DOA': [], 'max_DOA': [], 'mu_RF': [], 'min_RF': [],'max_RF': [], 'mu_PW': [], 'min_PW': [],'max_PW': [],'num': []
    }

    clusters_num = len(np.unique(testData.iloc[:, sIndex]))
    samples_m = np.zeros(frameNum)
    time_m = np.zeros(frameNum)  # 耗时统计
    precision_m = np.zeros((frameNum, clusters_num + 1))  # 分选精度统计
    recall_m = np.zeros((frameNum, clusters_num + 1))  # 分选精度统计
    Iterations_m = np.zeros(frameNum) # 迭代次数统计
    clusters_m = np.zeros(frameNum) # 统计每一时间帧分选识别到的类别中心数量
    CHI_m = np.zeros(frameNum) # 统计每一时间帧聚类指数
    SIL_m = np.zeros(frameNum)
    ARI_m = np.zeros(frameNum)
    NMI_m = np.zeros(frameNum)
    FMI_m = np.zeros(frameNum)
    purity_m = np.zeros(frameNum)
    dist_m = np.zeros(frameNum) # 识别到的类别中心与理论类别中心的距离
    label_nums = np.zeros(frameNum)

    # 存储所有时间帧产出的分选结果标签
    results = []

    # 提取全部真实类别的参数信息
    # true_label_means = extract_true_labels_info(dataset)
    # 存放可能增批的类别
    extra_label_means = {}

    # Create the per-frame plot directory only when plotting is enabled.
    folder_path = None
    if isPlot:
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M")
        folder_name = f"{timestamp}_for_{'Sort'}"
        folder_path = makedir(folder_name)

    history_stats = {} # 记录分选过程中出现过类别的统计信息
    purity_sum = []
    ARI_sum = []
    NMI_sum = []
    FMI_sum = []
    for frame in range(frameNum):
        frameIdx = np.where(
            (testData[column_names[1]] >= tStart + frameTime * frame) &
            (testData[column_names[1]] < tStart + frameTime * (frame + 1)))[0]  # Filter PDW within this frame
        frameRange = [np.min(frameIdx), np.max(frameIdx)]  # 每帧（真实）时间范围
        dataFrame = testData.iloc[frameIdx]

        samples_m[frame] = len(dataFrame)
        # sortedIndex = Sort(frame, dataFrame, fIndex, sIndex, dataset, true_label_means, extra_label_means, history_stats, S,
        #                    clusters_m, CHI_m, SIL_m, Iterations_m, time_m, precision_m, recall_m, ARI_m, NMI_m, FMI_m, purity_m, folder_path)
        sortedIndex = Sort(frame, dataFrame, fIndex, sIndex, history_stats, S,
                           clusters_m, CHI_m, SIL_m, Iterations_m, time_m, precision_m, recall_m, ARI_m, NMI_m, FMI_m, purity_m, folder_path)
        results.append(sortedIndex)
        print(f"Frame {frame}: ARI={ARI_m[frame]:.3f}, NMI={NMI_m[frame]:.3f}, FMI={FMI_m[frame]:.3f}, Purity={purity_m[frame]:.3f}")
        purity_sum.append(purity_m[frame])
        ARI_sum.append(ARI_m[frame])
        NMI_sum.append(NMI_m[frame])
        FMI_sum.append(FMI_m[frame])
    results_array = np.concatenate(results)
    print(f"Purity={sum(purity_sum)/frameNum:.3f}")
    print(f"ARI={sum(ARI_sum)/frameNum:.3f}")
    print(f"NMI={sum(NMI_sum)/frameNum:.3f}")
    print(f"FMI={sum(FMI_sum)/frameNum:.3f}")
    # 保存带分选标签的数据
    testData['dzkdgl ID'] = results_array
    testData.to_csv('PDW_receiver_labeled.csv', index=False, sep=',')

    end_time = time.time()
    elapsed_time = end_time - start_time
    print("文件:", file_path, "运行时间:", elapsed_time, "秒", end="\n")

if __name__ == "__main__":
    cli_args = _bounded_cli_args()
    run(cli_args[0] if cli_args else None)
