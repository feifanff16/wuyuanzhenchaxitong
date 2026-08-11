"""PDW 数据单位归一化 helper（共享模块）。

所有算法适配器（分选/识别/清洗）应统一调用本模块做单位换算，
避免各算法用不同阈值/系数导致"同一输入不同算法结果不同"。

## 标准单位约定（与 backend/app/api/data.py 的 STANDARD_FIELDS 一致）
    TOA → 秒（toa_s）
    RF  → MHz（rf_MHz）
    PW  → 微秒（pw_us）
    PA  → dBm（pa_dBm，不换算）
    DOA → 度（doa_deg，不换算）

## 单位推断规则
当列名没有明确单位后缀时，按值域中位数推断：
    TOA: median < 0.01 → 秒；否则 → 微秒（÷1e6 转秒）
    RF:  median ≥ 1e6 → Hz（÷1e6）；median < 100 → GHz（×1e3）；否则 → MHz
    PW:  median < 0.001 → 秒（×1e6）；median < 1 → 毫秒（×1e3）；否则 → 微秒

这些阈值基于雷达 PDW 的典型量级（TOA 秒级小数、RF 几千 MHz、PW 1~10 μs）。
"""

from __future__ import annotations

from typing import Optional

import pandas as pd


def _abs_median(series: pd.Series) -> float:
    """安全计算绝对中位数，空序列返回 NaN。"""
    median = series.dropna().abs().median()
    return float(median) if pd.notna(median) else float("nan")


def toa_to_seconds(series: pd.Series, column_name: Optional[str] = None) -> pd.Series:
    """将 TOA 序列统一换算为秒。

    优先按列名后缀判断，无后缀则按值域推断。
    """
    name = (column_name or "").lower()
    if any(token in name for token in ("us", "μs", "usec", "microsecond")):
        return series / 1_000_000.0
    if "ns" in name or "nsec" in name:
        return series / 1_000_000_000.0
    if "ms" in name or "msec" in name or "millisec" in name:
        return series / 1_000.0
    # 严格匹配秒级后缀（避免 pulse/asia 等误命中）
    import re
    if re.search(r'(_s|_sec|_seconds|\(s\))$', name):
        return series

    # 无明确后缀，按值域推断
    median = _abs_median(series)
    if pd.isna(median):
        return series
    # 典型秒级 TOA：0.000001 ~ 10（雷达观测窗口一般 < 100s）
    # 典型微秒级 TOA：100 ~ 1e9
    # 用 TOA 差分（PRI）中位数做二次校验：秒级差分在 1e-6~1e-2，
    # 微秒级差分在 1~1e4。若差分 > 0.1 则更可能是微秒。
    if median < 1.0:
        diffs = series.diff().abs().dropna()
        diff_median = diffs.median() if len(diffs) > 0 else 0
        if pd.notna(diff_median) and diff_median > 0.1:
            return series / 1_000_000.0  # 实际是微秒
        return series  # 已是秒
    return series / 1_000_000.0  # 微秒 → 秒


def rf_to_mhz(series: pd.Series, column_name: Optional[str] = None) -> pd.Series:
    """将 RF/CF 序列统一换算为 MHz。

    优先按列名后缀判断，无后缀则按值域推断。
    """
    name = (column_name or "").lower()
    if "hz" in name and "mhz" not in name and "khz" not in name and "ghz" not in name:
        return series / 1_000_000.0
    if "khz" in name:
        return series / 1_000.0
    if "ghz" in name:
        return series * 1_000.0
    if "mhz" in name:
        return series

    # 无明确后缀，按值域推断
    median = _abs_median(series)
    if pd.isna(median):
        return series
    if median >= 1_000_000.0:
        return series / 1_000_000.0  # Hz → MHz
    if median < 100.0:
        return series * 1_000.0  # GHz → MHz
    return series  # MHz


def pw_to_us(series: pd.Series, column_name: Optional[str] = None) -> pd.Series:
    """将 PW 序列统一换算为微秒。

    优先按列名后缀判断，无后缀则按值域推断。
    """
    name = (column_name or "").lower()
    if any(token in name for token in ("ns", "nsec")):
        return series / 1_000.0
    if "ms" in name or "msec" in name:
        return series * 1_000.0
    if "s" in name and "us" not in name and "μs" not in name:
        # 秒（但要排除 microsecond 的误匹配，上面已处理 us/μs）
        if name in ("pw_s", "pw(s)", "pw-seconds", "pulsewidth_s"):
            return series * 1_000_000.0
        # pw_us / pw(μs) 已经是微秒，直接返回
    if "us" in name or "μs" in name or "usec" in name:
        return series

    # 无明确后缀，按值域推断
    median = _abs_median(series)
    if pd.isna(median):
        return series
    if median < 0.001:
        return series * 1_000_000.0  # 秒 → 微秒
    if 0.001 <= median < 0.1:
        return series * 1_000.0  # 毫秒 → 微秒
    return series  # 微秒（0.1μs 以上都是合理的脉冲宽度）


def pa_to_dbm(series: pd.Series, column_name: Optional[str] = None) -> pd.Series:
    """PA 单位目前不做换算（dBm 是唯一约定），保留接口以便后续扩展。"""
    return series


def doa_to_deg(series: pd.Series, column_name: Optional[str] = None) -> pd.Series:
    """DOA 单位目前不做换算（度是唯一约定），保留接口以便后续扩展。"""
    return series
