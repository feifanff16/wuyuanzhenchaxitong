"""PRI-based pulse deinterleaving (connect_select_pro algorithm).

Originally translated from MATLAB connect_select_pro.m.
Shared between chengdian1 sorting and identification plugins.
"""

from __future__ import annotations

import math
from typing import List, Sequence, Tuple

import numpy as np

# ── _combine parameters ──────────────────────────────────────────
# Time buffer (in TOA units, typically μs) used when checking whether
# two pulse-train intervals overlap.  Intervals separated by less than
# this margin are considered conflicting and the candidate radar is
# rejected.  Value derived from the original MATLAB implementation.
_MIN_PULSE_TRAIN_SEPARATION = 400


def connect_select_pro(
    toa: Sequence[float],
    rf: Sequence[float],
    pri_min: float,
    pri_max: float,
    theta: float,
    block_conbine_num: int,
    con_num: int,
    pulse_num_thr: int,
    space: float,
    jit_num: int,
) -> Tuple[np.ndarray, int]:
    """Python translation of connect_select_pro.m.

    Returns
    -------
    labels:
        One-dimensional integer labels. Label values keep the MATLAB convention:
        0 means unclassified, 1..radar_no are radar IDs.
    radar_no:
        Number of separated radars.
    """
    toa_arr = np.asarray(toa, dtype=float).reshape(-1)
    rf_arr = np.asarray(rf, dtype=float).reshape(-1)

    block_conbine_num = int(block_conbine_num)
    con_num = int(con_num)
    pulse_num_thr = int(pulse_num_thr)
    jit_num = int(jit_num)

    dtoa_matrix, num, pulse_no = _count(toa_arr, pri_min, pri_max, theta)

    radar_no = 0
    labels = np.zeros(len(toa_arr), dtype=int)
    pulse_no_final: List[np.ndarray] = []

    while True:
        if len(num) == 0:
            break

        index_1based = int(np.argmax(num)) + 1
        t_frame = pri_min + index_1based * theta

        block_scores = []
        for i_1based in range(1, block_conbine_num + 1):
            start_1based = max(index_1based + i_1based - block_conbine_num, 1)
            end_1based = min(index_1based + i_1based - 1, len(num))
            block_scores.append(float(np.sum(num[start_1based - 1 : end_1based])))

        index_block_1based = int(np.argmax(block_scores)) + 1
        start_bin_1based = max(index_1based + index_block_1based - block_conbine_num, 1)
        end_bin_1based = min(index_1based + index_block_1based - 1, len(num))

        pulse_parts = [
            pulse_no[i]
            for i in range(start_bin_1based - 1, end_bin_1based)
            if len(pulse_no[i]) > 0
        ]
        if pulse_parts:
            pulse = np.vstack(pulse_parts)
            order = np.lexsort((pulse[:, 1], pulse[:, 0]))
            pulse = pulse[order]
            pulse_out = _select(pulse, con_num)
        else:
            pulse_out = np.array([], dtype=int)

        if len(pulse_out) >= pulse_num_thr:
            print(t_frame)
            radar_no += 1
            pulse_no_final.append(pulse_out)
            dtoa_matrix, num, pulse_no = _count_update(
                dtoa_matrix, pri_min, pri_max, theta, pulse_out
            )
        else:
            break

    if radar_no > 0:
        for radar_idx, pulse_idx in enumerate(pulse_no_final, start=1):
            labels[pulse_idx] = radar_idx
        labels, radar_no = _combine(toa_arr, labels, space)

    if int(np.sum(labels == 0)) >= jit_num:
        idx = np.flatnonzero(labels == 0)
        outlier_mask = _rmoutliers_median(rf_arr[idx])
        idx_keep = idx[~outlier_mask]
        radar_no += 1
        labels[idx_keep] = radar_no

    return labels, int(radar_no)


def _n_blocks(pri_min: float, pri_max: float, theta: float) -> int:
    if theta <= 0:
        raise ValueError("theta must be positive")
    return int(math.ceil((pri_max - pri_min) / theta))


def _bin_index_0based(delta: float, pri_min: float, theta: float) -> int:
    return int(math.ceil((delta - pri_min) / theta)) - 1


def _count(
    toa: np.ndarray, pri_min: float, pri_max: float, theta: float
) -> Tuple[np.ndarray, np.ndarray, List[np.ndarray]]:
    n = len(toa)
    dtoa_matrix = np.zeros((n, n), dtype=float)
    n_block = _n_blocks(pri_min, pri_max, theta)
    num = np.zeros(n_block, dtype=float)
    pulse_no_lists: List[List[Tuple[int, int]]] = [[] for _ in range(n_block)]

    for i in range(n - 1):
        for j in range(i + 1, n):
            dtoa = toa[j] - toa[i]
            dtoa_matrix[i, j] = dtoa
            if pri_min < dtoa < pri_max:
                idx = _bin_index_0based(dtoa, pri_min, theta)
                if 0 <= idx < n_block:
                    num[idx] += 1
                    pulse_no_lists[idx].append((i, j))
            elif dtoa <= pri_min:
                continue
            else:
                break

    pulse_no = [
        np.asarray(items, dtype=int).reshape((-1, 2))
        if items
        else np.empty((0, 2), dtype=int)
        for items in pulse_no_lists
    ]
    return dtoa_matrix, num, pulse_no


def _count_update(
    dtoa_matrix: np.ndarray,
    pri_min: float,
    pri_max: float,
    theta: float,
    pulse_out: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray, List[np.ndarray]]:
    n_block = _n_blocks(pri_min, pri_max, theta)
    num = np.zeros(n_block, dtype=float)
    pulse_no_lists: List[List[Tuple[int, int]]] = [[] for _ in range(n_block)]

    for idx in np.asarray(pulse_out, dtype=int).reshape(-1):
        dtoa_matrix[idx, :] = 0
        dtoa_matrix[:, idx] = 0

    row, col = np.where((dtoa_matrix > pri_min) & (dtoa_matrix < pri_max))
    for i, j in zip(row.tolist(), col.tolist()):
        dtoa = dtoa_matrix[i, j]
        idx = _bin_index_0based(dtoa, pri_min, theta)
        if 0 <= idx < n_block:
            num[idx] += 1
            pulse_no_lists[idx].append((i, j))

    pulse_no = [
        np.asarray(items, dtype=int).reshape((-1, 2))
        if items
        else np.empty((0, 2), dtype=int)
        for items in pulse_no_lists
    ]
    return dtoa_matrix, num, pulse_no


def _select(data: np.ndarray, num: int) -> np.ndarray:
    if len(data) == 0:
        return np.array([], dtype=int)

    data_left = data[:, 0].astype(int).copy()
    data_right = data[:, 1].astype(int).copy()
    start_index = 0
    pulse: List[int] = []

    while start_index < len(data_left) - 1:
        value = data_right[start_index]
        index = np.flatnonzero(data_left == value)
        pulse_no = [int(data_left[start_index]), int(data_right[start_index])]
        row = [start_index]

        while len(index) > 0:
            values = data_right[index]
            logic_id = np.isin(values, data_left)
            found = np.flatnonzero(logic_id)
            if len(found) == 0:
                pulse_no.append(int(values[0]))
                row.append(int(index[0]))
                index = np.array([], dtype=int)
            else:
                first = int(found[0])
                value = int(values[first])
                pulse_no.append(value)
                row.append(int(index[first]))
                index = np.flatnonzero(data_left == value)

        if len(pulse_no) >= num:
            keep_mask = np.ones(len(data_right), dtype=bool)
            keep_mask[row] = False
            data_left = data_left[keep_mask]
            data_right = data_right[keep_mask]
            pulse.extend(pulse_no)
        else:
            start_index += 1

    if not pulse:
        return np.array([], dtype=int)
    return np.unique(np.asarray(pulse, dtype=int))


def _combine(toa: np.ndarray, labels_in: np.ndarray, space: float) -> Tuple[np.ndarray, int]:
    labels_out = labels_in.copy()
    max_label = int(np.max(labels_out)) if len(labels_out) else 0

    if max_label > 1:
        num_final = 0
        matrix_final: List[np.ndarray] = []

        for label_value in range(1, max_label + 1):
            toa_label = toa[labels_out == label_value]
            if len(toa_label) == 0:
                continue

            split_idx = np.flatnonzero(np.diff(toa_label) > space)
            if len(split_idx) == 0:
                matrix_in = np.array([[toa_label[0], toa_label[-1]]], dtype=float)
            else:
                left = np.concatenate(([toa_label[0]], toa_label[split_idx + 1]))
                right = np.concatenate((toa_label[split_idx], [toa_label[-1]]))
                matrix_in = np.column_stack((left, right))

            if not matrix_final:
                num_final += 1
                matrix_final.append(matrix_in)
                labels_out[labels_out == label_value] = num_final
                continue

            flag = False
            for final_idx in range(num_final):
                matrix_com = matrix_final[final_idx]
                candidate_ok = True
                for interval_in in matrix_in:
                    if not candidate_ok:
                        break
                    for interval_com in matrix_com:
                        if (
                            interval_in[0] > interval_com[1] - _MIN_PULSE_TRAIN_SEPARATION
                            or interval_in[1] < interval_com[0] + _MIN_PULSE_TRAIN_SEPARATION
                        ):
                            continue
                        candidate_ok = False
                        break

                if candidate_ok:
                    matrix_final[final_idx] = np.vstack((matrix_com, matrix_in))
                    labels_out[labels_out == label_value] = final_idx + 1
                    flag = True
                    break

            if not flag:
                num_final += 1
                matrix_final.append(matrix_in)
                labels_out[labels_out == label_value] = num_final
    else:
        num_final = 1

    return labels_out, int(num_final)


def _rmoutliers_median(values: np.ndarray) -> np.ndarray:
    values = np.asarray(values, dtype=float).reshape(-1)
    if len(values) == 0:
        return np.zeros(0, dtype=bool)

    finite_mask = np.isfinite(values)
    outliers = ~finite_mask
    finite_values = values[finite_mask]
    if len(finite_values) == 0:
        return outliers

    median = float(np.median(finite_values))
    mad = float(np.median(np.abs(finite_values - median)))
    if mad > 0:
        threshold = 3.0 * 1.4826 * mad
        outliers[finite_mask] = np.abs(finite_values - median) > threshold
        return outliers

    q1, q3 = np.percentile(finite_values, [25, 75])
    iqr = float(q3 - q1)
    if iqr > 0:
        lower = q1 - 1.5 * iqr
        upper = q3 + 1.5 * iqr
        outliers[finite_mask] = (finite_values < lower) | (finite_values > upper)
    else:
        outliers[finite_mask] = False
    return outliers
