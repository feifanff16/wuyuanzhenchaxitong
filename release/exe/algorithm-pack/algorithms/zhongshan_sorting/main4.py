"""
main4.py - 雷达信号分选主流程
============================
原始MATLAB main4.mlx 的Python转换。

流程：
    读取CSV → 3D可视化 → PW门限去噪 → Clique聚类去噪
    → Clique主聚类 → TOA-PA细化 → 簇融合 → 特征合并
    → 孤立点分类 → 准确率评估 → 最终3D可视化

依赖：
    pip install numpy scipy matplotlib
"""

import numpy as np
import os
import sys

# ================================================================
# Windows控制台编码修正：让UTF-8中文正常显示
# ================================================================
if sys.platform == 'win32':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

# 将项目根目录加入路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from radar_clustering import (
    Draw3D,
    Clique_main2,
    Clique_Refine,
    ClusterFeatureStat,
    data_cluster_blending,
    MergeCluster,
    data_outlier_classify,
    SortAccuracy,
)


def main():
    # ================================================================
    # 1. 读取数据文件
    # ================================================================
    #print("=" * 60)
    #print("雷达信号分选处理 - Python版")
    #print("=" * 60)

    # 数据文件路径 (按需修改)
    data_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        'sort_data',
        'PDW_receiver_unknow.csv'
    )

    #print(f"读取数据: {data_path}")
    # CSV有表头, 使用skiprows跳过; usecols只读前6列数值列,跳过第7列字符串(dzkdgl ID)
    data = np.loadtxt(data_path, delimiter=',', skiprows=1, usecols=(0, 1, 2, 3, 4, 5))

    # CF单位转换: MHz → Hz
    data[:, 3] *= 1e6
    # PW单位转换: µs → s
    data[:, 4] *= 1e-6

    # 添加虚拟is_noise列(全0)—PDW_receiver无噪声标志,维持列索引兼容
    data = np.column_stack([data, np.zeros(data.shape[0], dtype=int)])
    # 添加第8列, 初始化为1 (用于存放分选标签)
    data = np.column_stack([data, np.ones(data.shape[0], dtype=int)])

    # ================================================================
    # 数据列解释 (PDW_receiver格式)
    # 第1列: RadarID (真实标签/雷达标识)
    # 第2列: TOA - 到达时间 (s)
    # 第3列: DOA - 到达角度 (°)
    # 第4列: CF - 载频频率 (原MHz,已转为Hz)
    # 第5列: PW - 脉冲宽度 (原µs,已转为s)
    # 第6列: PA - 脉冲幅度
    # 第7列: is_noise - 虚拟噪声标志 (PDW_receiver无此列, 固定为0)
    # 第8列: 分选标签
    # ================================================================

    # 显示数据信息
    #print(f"\n数据维度: {data.shape[0]}行 × {data.shape[1]}列")

    #print("前5行数据:")
    #print(f"{'':>8}  {'RadarID':>8}  {'TOA':>8}  {'DOA':>8}  {'CF':>12}  {'PW':>10}  {'PA':>8}  {'is_noise':>8}  {'label':>8}")
    #print("-" * 96)
    for i in range(min(5, data.shape[0])):
        row = data[i]
        #print(f"第{i+1}行:  {row[0]:8.0f}  {row[1]:8.0f}  {row[2]:8.4f}  {row[3]:12.2e}  {row[4]:10.2e}  {row[5]:8.4f}  {row[6]:8.0f}  {row[7]:8.0f}")

    # 提取各列
    ID = data[:, 0]
    TOA = data[:, 1]
    DOA = data[:, 2]
    RF = data[:, 3]
    PW = data[:, 4]
    PA = data[:, 5]
    is_noise = data[:, 6]

    # 统计 — PDW_receiver无噪声标志,is_noise全为0
    num_noise = int(np.sum(is_noise == 1))
    num_signal = int(np.sum(is_noise == 0))
    #print(f"\n噪声数据: {num_noise}条 (PDW_receiver无噪声标志)")
    #print(f"信号数据: {num_signal}条")

    # ================================================================
    # 2. 初始3D可视化 (DOA, RF, PW 按ID着色)
    # ================================================================
    #print("\n[初始3D可视化] DOA × RF × PW (按ID着色)...")
    #Draw3D(data[:, [2, 3, 4]], data[:, 0])

    # ================================================================
    # 3. 第一阶段去噪: PW门限去噪
    # ================================================================
    #print("\n" + "=" * 60)
    #print("第一阶段: PW门限去噪")
    #print("=" * 60)

    PW_threshold = 0e-6  # 10 ns
    pw_noise_idx = PW < PW_threshold
    num_pw_noise = int(np.sum(pw_noise_idx))
    data[pw_noise_idx, 7] = 0  # 第8列置0 (噪声)

    #print(f"PW门限 (10 ns) 检测噪声: {num_pw_noise}条")

    # ================================================================
    # 4. 第二阶段去噪: Clique网格聚类去噪
    # ================================================================
    #print("\n" + "=" * 60)
    #print("第二阶段: Clique网格聚类去噪")
    #print("=" * 60)

    valid_idx = data[:, 7] != 0
    valid_data = data[valid_idx]

    factor_chosen = [2, 3, 4]  # DOA, RF, PW (0-based: 2,3,4)
    default_res_fix = [5e-2, 0, 2, 50e6, 5e-6, 2]

    label = Clique_main2(
        valid_data[:, factor_chosen],
        [default_res_fix[i] for i in factor_chosen],
        gate=1,
        thr1_f=1
    )

    # Clique结果中label=0的认为噪声
    clique_noise_idx = label == 0
    # 修正: 链式索引会创建副本, 需要用直接索引
    valid_pos = np.where(valid_idx)[0]
    data[valid_pos[clique_noise_idx], 7] = 0

    #print(f"Clique去噪: 标记 {int(np.sum(clique_noise_idx))} 个点为噪声")

    # ================================================================
    # 5. 主聚类
    # ================================================================
    #print("\n" + "=" * 60)
    #print("主聚类: Clique网格聚类")
    #print("=" * 60)

    valid_idx = data[:, 7] != 0
    valid_data = data[valid_idx]

    default_res = [5e-2, 0, 1, 1e6, 1e-6, 100]
    factor_chosen = [2, 3, 4]  # DOA, RF, PW

    eval_label = Clique_main2(
        valid_data[:, factor_chosen],
        [default_res[i] for i in factor_chosen],
        gate=1,
        thr1_f=1
    )

    # 写入聚类结果
    valid_pos = np.where(valid_idx)[0]
    data[valid_pos, 7] = eval_label

    # 主聚类后噪声点统计
    num_noise_after = int(np.sum(data[:, 7] == 0))
    num_signal_after = int(np.sum(data[:, 7] != 0))
    noise_ratio = num_noise_after / data.shape[0] * 100
    #print(f"主聚类完成: 噪声 {num_noise_after} 条 ({noise_ratio:.2f}%), 信号 {num_signal_after} 条")

    num_clusters = len(np.unique(data[data[:, 7] != 0, 7]))
    print(f"[主聚类后] 簇数目: {num_clusters}")

    # ================================================================
    # 6. TOA-PA二次约束 (Clique_Refine)
    # ================================================================
    #print("\n[Clique_Refine] TOA-PA二次约束细化...")
    data = Clique_Refine(data, default_res)

    # Refine后噪声点统计
    num_noise_refine = int(np.sum(data[:, 7] == 0))
    num_signal_refine = int(np.sum(data[:, 7] != 0))
    noise_refine_new = num_noise_refine - num_noise_after  # 新增噪声
    #print(f"Refine完成: 噪声 {num_noise_refine} 条 (新增 {noise_refine_new} 条), 信号 {num_signal_refine} 条")

    num_clusters = len(np.unique(data[data[:, 7] != 0, 7]))
    print(f"[二次约束后] 簇数目: {num_clusters}")    # ================================================================
    # 7. 簇特征统计
    # ================================================================
    #print("\n[ClusterFeatureStat] 簇特征统计...")
    cluster_feature = ClusterFeatureStat(data)

    # ================================================================
    # 8. 脉冲簇合批融合
    # ================================================================
    #print("\n[data_cluster_blending] 簇融合...")
    data = data_cluster_blending(data)

    num_clusters = len(np.unique(data[data[:, 7] != 0, 7]))
    print(f"[簇合批融合后] 簇数目: {num_clusters}")    # ================================================================
    # 9. 再次簇特征统计
    # ================================================================
    #print("\n[ClusterFeatureStat] 再次簇特征统计...")
    cluster_feature = ClusterFeatureStat(data)

    # ================================================================
    # 10. 簇合并 (MergeCluster)
    # ================================================================
    #print("\n[MergeCluster] 基于特征的簇合并...")
    data = MergeCluster(data, cluster_feature)

    # MergeCluster后噪声点统计
    num_noise_merge = int(np.sum(data[:, 7] == 0))
    num_signal_merge = int(np.sum(data[:, 7] != 0))
    #print(f"MergeCluster完成: 噪声 {num_noise_merge} 条, 信号 {num_signal_merge} 条")

    num_clusters = len(np.unique(data[data[:, 7] != 0, 7]))
    print(f"[簇合并后] 簇数目: {num_clusters}")



    # ================================================================
    # 12. 分选准确率计算
    # ================================================================
    #print("\n" + "=" * 60)
    #print("分选准确率评估")
    #print("=" * 60)
    accuracy, confusion_matrix, map_label = SortAccuracy(data)

    print(f"\n分选准确率: {accuracy:.4f} ({accuracy * 100:.2f}%)")
    print(f"混淆矩阵维度: {confusion_matrix.shape}")
    ##print(f"标签映射:\n{map_label}")

    # ================================================================
    # 13. 最终3D可视化 (按分选标签着色)
    # ================================================================
    #print("\n[最终3D可视化] DOA × RF × PW (按分选标签着色)...")
    #Draw3D(data[:, [2, 3, 4]], data[:, 7])

    # ================================================================
    # 14. 保存分选结果到CSV
    # ================================================================
    #print("\n[保存结果] 保存分选结果到CSV...")
    output_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sort_result')
    os.makedirs(output_dir, exist_ok=True)
    output_path = os.path.join(output_dir, 'PDW_receiver_sorted_result.csv')

    # 数据列: RadarID, TOA, DOA, CF, PW, PA, is_noise(虚拟), label
    # 保存时去掉虚拟is_noise列,只保留有意义的7列
    header = 'RadarID,TOA(s),DOA(deg),CF(Hz),PW(s),PA,label'
    np.savetxt(output_path, data[:, [0, 1, 2, 3, 4, 5, 7]],
               delimiter=',', header=header, fmt='%d,%.15e,%.6f,%.6e,%.6e,%.6f,%d', comments='')
    #print(f"分选结果已保存: {output_path}")
    #print(f"共 {data.shape[0]} 行数据")

    #print("\n" + "=" * 60)
    #print("处理完成!")
    #print("=" * 60)

    return data, accuracy, confusion_matrix, map_label


if __name__ == '__main__':
    data, accuracy, confusion_matrix, map_label = main()
