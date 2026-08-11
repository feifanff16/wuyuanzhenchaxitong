"""
Clique_main2 - 基于网格密度的聚类算法
=====================================
原始MATLAB代码的Python转换。

功能：
    对多维数据进行网格划分，基于密度进行聚类。

参数：
    test_cell : ndarray (N×col)
        输入数据，每列一个维度
    pres : array_like
        每个维度的网格分辨率
    gate : int
        门限模式: 1=简单门限, 其他=两级门限+中密度过滤
    thr1_f : int
        阈值计算模式: 0=自动计算, 1=手动固定阈值
    Doathres1 : float
        保留参数（thr1_f=1时被覆盖为2）

返回：
    label : ndarray (N,)
        每个数据点的聚类标签（0表示噪声）
"""

import numpy as np
from itertools import product


def Clique_main2(test_cell, pres, gate=1, thr1_f=0, Doathres1=2):
    test_cell = np.asarray(test_cell, dtype=float)
    pres = np.asarray(pres, dtype=float)

    row, col = test_cell.shape

    # 空数据检查
    if row == 0 or col == 0:
        return np.zeros(row, dtype=int)

    # 单点数据
    if row == 1:
        return np.array([1], dtype=int)

    # pres维度检查
    if len(pres) < col:
        raise ValueError(
            f"pres长度不足，当前pres长度={len(pres)}，输入维度={col}"
        )

    # ============================================================
    # 自动生成range
    # ============================================================
    ranges = np.zeros((col, 2))
    for i in range(col):
        temp = test_cell[:, i]
        temp = temp[~np.isnan(temp)]
        if len(temp) == 0:
            ranges[i] = [0, 1]
            continue

        paramin = np.floor(np.min(temp))
        paramax = np.ceil(np.max(temp))

        if paramax <= paramin:
            if pres[i] > 0:
                paramax = paramin + pres[i]
            else:
                paramax = paramin + 1

        ranges[i] = [paramin, paramax]

    # ============================================================
    # 网格划分
    # ============================================================
    paraedge = []  # 每个元素: (edge_vector, grid_data, num_grids)
    # grid_data: [sequential_grid_indices; density_per_grid]

    for i in range(col):
        if pres[i] <= 0:
            _pres = np.finfo(float).eps
        else:
            _pres = pres[i]

        paramax = ranges[i, 1]
        paramin = ranges[i, 0]

        if paramax - paramin <= _pres:
            paraedge_temp = np.array([paramin, paramax])
            Gridnum = 1
        else:
            paraedge_temp = np.arange(paramin - _pres, paramax + _pres + 1e-12, _pres)
            Gridnum = len(paraedge_temp) - 1

        # grid_data: 第一行是顺序网格索引, 第二行是密度
        grid_data = np.zeros((2, Gridnum))
        # 对应MATLAB的 paraedge{i,2} = cat(1, paraedge{i,2}, grid_dens)
        # MATLAB中: paraedge{i,2}的第一行来自原始赋值(顺序索引), 第二行是grid_dens

        paraedge.append([paraedge_temp, grid_data, Gridnum])

    # ============================================================
    # 一维网格映射
    # ============================================================
    data_gri = np.zeros_like(test_cell, dtype=int)
    idx_last = []  # 每个元素: (PriIdx数组, 长度)
    num_list = np.zeros(col, dtype=int)

    for i in range(col):
        par_list = paraedge[i][0]
        grid_dens_row = np.zeros(len(par_list) - 1, dtype=float)
        # MATLAB: paraedge{i,2} = cat(1, paraedge{i,2}, grid_dens)
        # 将grid_dens合并到grid_data的第二行
        old_grid_data = paraedge[i][1]
        # old_grid_data shape: (2, old_cols) -> 扩展列到匹配新尺寸
        # 实际上这里需要重建数据结构

        # 重新理解: paraedge{i,2}在MATLAB中被重新赋值为 cat(1, paraedge{i,2}, grid_dens)
        # 所以最终 paraedge{i,2} 有两行:
        #   第一行: 初始的索引序列 (Gridnum)
        #   第二行: grid_dens (每格密度)

        # 但后面代码中 paraedge{i,2}(2,PriIdx_j) = length(idx_j)
        # 所以第二行初始化为0, 然后逐个填充

        # 重新初始化 grid_data
        n_grids = len(par_list) - 1
        grid_data = np.zeros((2, n_grids))
        grid_data[0, :] = np.arange(1, n_grids + 1)  # 顺序索引从1开始
        paraedge[i][1] = grid_data
        paraedge[i][2] = n_grids

        par_i = test_cell[:, i]
        detal_i = pres[i] if pres[i] > 0 else np.finfo(float).eps
        paramin_i = ranges[i, 0]

        # floor((value - min) / pres) + 2
        # +2 是因为: 索引1用于边界外(左侧), 索引2+用于网格内
        par_idx = np.floor((par_i - paramin_i) / detal_i).astype(int) + 2

        # 限制有效范围
        # par_idx 应该在 2 到 n_grids+1 之间
        # 但为了安全, 我们限制到有效网格索引范围
        max_allowed = n_grids + 1
        par_idx = np.clip(par_idx, 1, max_allowed)

        PriIdx = np.unique(par_idx)

        for j, PriIdx_j in enumerate(PriIdx):
            idx_j = np.where(par_idx == PriIdx_j)[0]
            data_gri[idx_j, i] = j + 1  # 1-based sequential index
            if 1 <= PriIdx_j <= n_grids:
                paraedge[i][1][1, PriIdx_j - 1] = len(idx_j)

        idx_last.append((PriIdx, len(PriIdx)))
        num_list[i] = len(PriIdx)

    # 删除空列
    for i in range(col):
        grid_data = paraedge[i][1]
        non_zero_mask = grid_data[1, :] != 0
        if np.any(~non_zero_mask):
            # 只保留有数据的列
            paraedge[i][1] = grid_data[:, non_zero_mask]
            paraedge[i][0] = paraedge[i][0][:-1][non_zero_mask]  # 去掉最后一个边界
            # 修正: paraedge[i][0] 长度应该对应网格数
            # 重新计算
            edges = paraedge[i][0]
            # edges可能被截断, 需要重建
            paraedge[i][0] = edges
            paraedge[i][2] = np.sum(non_zero_mask)

    # ============================================================
    # 网格组合 - 生成所有可能的网格索引组合
    # ============================================================
    grid_num = int(np.prod(num_list))
    if grid_num == 0:
        return np.zeros(row, dtype=int)

    grid_idx = np.zeros((grid_num, col), dtype=int)

    for i in range(col):
        reidx_time = grid_num // int(np.prod(num_list[:col - i]))
        idx_temp = np.repeat(idx_last[col - 1 - i][0], reidx_time)

        remat_time = grid_num // (reidx_time * num_list[col - 1 - i])
        mat_temp = np.tile(idx_temp, remat_time)
        grid_idx[:, col - 1 - i] = mat_temp

    # ============================================================
    # 计算每个数据点的线性网格索引
    # ============================================================
    idx_temp = np.zeros(data_gri.shape[0], dtype=int)
    for i in range(col):
        idx_i = data_gri[:, i]
        if i != col - 1:
            idx_temp += (idx_i - 1) * int(np.prod(num_list[i + 1:]))
        else:
            idx_temp += idx_i

    # 计算每个网格的密度
    grid_dens = np.zeros(grid_num, dtype=float)
    uni_grid, counts = np.unique(idx_temp, return_counts=True)
    for ug, cnt in zip(uni_grid, counts):
        if 1 <= ug <= grid_num:
            grid_dens[ug - 1] = cnt  # 1-based -> 0-based

    data_gri = np.column_stack([data_gri, idx_temp])

    # ============================================================
    # 删除空网格
    # ============================================================
    fit_idx = np.where(grid_dens != 0)[0]
    grid_dens = grid_dens[fit_idx]
    grid_idx = grid_idx[fit_idx]
    # grid_cell not needed explicitly for Python

    # 重编号线性索引
    uni_idx = np.unique(data_gri[:, -1])
    for j, u in enumerate(uni_idx):
        mask = data_gri[:, -1] == u
        data_gri[mask, -1] = j + 1  # 1-based

    # ============================================================
    # 阈值计算
    # ============================================================
    Gridnum_all = np.prod([p[2] for p in paraedge])
    Gridensum = np.sum(grid_dens)
    Gridenmax = np.max(grid_dens) if len(grid_dens) > 0 else 0
    Gridenmin = np.min(grid_dens) if len(grid_dens) > 0 else 0

    if thr1_f:
        Doathres1 = 2
        Doathres2 = 2
    else:
        Doathres1 = 0.5 * (Gridensum / Gridnum_all)
        Doathres2 = 0.5 * (Gridensum / Gridnum_all + Gridenmin)

    Doathres3 = 0.5 * (Gridensum / Gridnum_all + Gridenmax)

    grid_type = np.zeros(len(grid_dens), dtype=int)

    if gate == 1:
        idx_1 = grid_dens >= Doathres1
        grid_type[idx_1] = 2
    else:
        for i in range(len(grid_dens)):
            if grid_dens[i] >= Doathres2:
                grid_type[i] = 1
            if grid_dens[i] >= Doathres3:
                grid_type[i] = 2

    # ============================================================
    # 连通网格聚类
    # ============================================================
    grid_label = np.zeros(len(grid_type), dtype=int)
    label_idx = 1

    for i in range(len(grid_idx)):
        if grid_type[i] == 0:
            continue

        current_idx = grid_idx[i]
        sub_idx = np.abs(grid_idx - current_idx)

        # 在所有维度上距离 <= 1
        con_mask = np.all(sub_idx <= 1, axis=1)
        con_idx = np.where(con_mask)[0]

        label_list = grid_label[con_idx]
        cluster_idx = np.where(label_list != 0)[0]

        if len(cluster_idx) == 0:
            grid_label[con_idx] = label_idx
            label_idx += 1
        else:
            label_uni = np.unique(label_list[cluster_idx])
            if len(label_uni) > 1:
                for j in range(1, len(label_uni)):
                    idx_j = np.where(grid_label == label_uni[j])[0]
                    con_idx = np.unique(np.concatenate([con_idx, idx_j]))

            grid_label[con_idx] = label_uni[0]

    # ============================================================
    # 中密度过滤（仅gate != 1时）
    # ============================================================
    if gate != 1:
        cluster_max = np.max(grid_label) if len(grid_label) > 0 else 0
        for i in range(1, cluster_max + 1):
            label_mask = grid_label == i
            grid_temp = grid_type[label_mask]
            has_dense = np.any(grid_temp == 2)
            if not has_dense:
                grid_label[label_mask] = 0

    # ============================================================
    # 数据标注
    # ============================================================
    # 修正: data_gri[:, -1] 是重编号后的1-based索引
    # grid_belong = data_gri[:, -1] 直接作为grid_label的索引
    # 但grid_label只对应非空网格, 所以需要映射

    # 重新计算: fit_idx 是非空网格的原始索引
    # data_gri[:, -1] 重编号后是 1..len(fit_idx)
    # 所以 data_gri[:, -1] - 1 可以直接索引 grid_label

    grid_belong = data_gri[:, -1].astype(int) - 1  # 0-based for Python
    max_belong = np.max(grid_belong) if len(grid_belong) > 0 else -1

    # 确保grid_label长度足够
    if max_belong >= len(grid_label):
        # 扩展grid_label
        extra = np.zeros(max_belong - len(grid_label) + 1, dtype=int)
        grid_label = np.concatenate([grid_label, extra])

    label = grid_label[grid_belong]

    # ============================================================
    # label 修正 - 连续化
    # ============================================================
    label_uni = np.unique(label)
    label_current = 1
    for lu in label_uni:
        if lu == 0:
            continue
        mask = label == lu
        label[mask] = label_current
        label_current += 1

    return label
