"""
Draw3D - 三维散点图绘制
=======================
原始MATLAB代码的Python转换。

功能：
    绘制三维散点图，不同类别用不同颜色显示。

参数：
    data : ndarray (N×3)
        参与绘制的三维数据
    label : array_like (N,)
        每个点的类别标签
    labels : list
        坐标轴标签，默认为 ['参数1', '参数2', '参数3']
"""

import numpy as np
import matplotlib.pyplot as plt
from mpl_toolkits.mplot3d import Axes3D


# 颜色表 (RGB 0-255 转 0-1)
COLOR_TABLE = np.array([
    [220, 220, 220],
    [105, 105, 105],
    [0, 0, 0],
    [139, 0, 0],
    [255, 0, 0],
    [255, 140, 0],
    [255, 165, 0],
    [255, 250, 205],
    [255, 255, 0],
    [173, 255, 47],
    [50, 205, 50],
    [0, 255, 255],
    [0, 191, 255],
    [0, 0, 255],
    [186, 85, 211],
    [255, 182, 193],
    [205, 133, 63],
    [233, 150, 122],
    [255, 218, 185],
    [240, 230, 140],
    [226, 227, 127],
    [177, 240, 171],
    [163, 212, 98],
    [102, 193, 186],
    [94, 202, 101],
]) / 255.0


def Draw3D(data, label, labels=None):
    data = np.asarray(data)
    label = np.asarray(label).ravel()

    if labels is None:
        labels = ['参数1', '参数2', '参数3']

    fig = plt.figure(figsize=(10, 8))
    ax = fig.add_subplot(111, projection='3d')

    num = int(np.max(label))
    legend_list = []

    for i in range(0, num + 1):
        idx = label == i
        draw_class = data[idx]

        if len(draw_class) == 0:
            continue

        color_idx = min(i, len(COLOR_TABLE) - 1)
        ax.scatter(
            draw_class[:, 0],
            draw_class[:, 1],
            draw_class[:, 2],
            c=[COLOR_TABLE[color_idx]],
            s=10,
            marker='.'
        )

        if i == 0:
            legend_temp = '噪声点'
        else:
            legend_temp = f'雷达{i}'

        legend_list.append(legend_temp)

    ax.set_xlabel(labels[0], fontsize=12)
    ax.set_ylabel(labels[1], fontsize=12)
    ax.set_zlabel(labels[2], fontsize=12)

    if legend_list:
        ax.legend(legend_list)

    ax.set_title('雷达参数分布')
    ax.grid(True)

    plt.tight_layout()
    plt.show()

    return fig
