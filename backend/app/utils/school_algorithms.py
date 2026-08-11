"""学校 → 算法清单的权威映射。

用于"分校算法权限"：每个学校账号只能修改/运行自己学校开发的算法。
admin 不受限，可改任意算法。

学校 key 与 algorithms/*/manifest.json 里的 algorithm_id 前缀对应：
- chengdian1_*  → 电子科技大学1（成电1）
- chengdian2_*  → 电子科技大学2（成电2）
- xidian_*      → 西安电子科技大学（西电）
- zhongshan_*   → 中山大学
- pdw_cleaning  → 东南大学（数据清洗算法）
"""

from __future__ import annotations

from typing import Optional

# 每个学校用户能管理的算法 algorithm_id 列表。
# 新增学校算法时，需在此处同步登记；否则该学校用户改不了。
SCHOOL_ALGORITHMS: dict[str, list[str]] = {
    "chengdian1": [
        "chengdian1_sorting_v1",
        "chengdian1_recognition_v1",
    ],
    "chengdian2": [
        "chengdian2_sorting_v1",
        "chengdian2_recognition_v1",
    ],
    "xidian": [
        "xidian_sorting",
        "xidian_cnn_transformer_identify",
    ],
    "zhongshan": [
        "zhongshan_sorting_v1",
        "zhongshan_recognition_v1",
    ],
    # 东南大学：数据清洗算法
    "dongnan": [
        "pdw_cleaning_v1",
    ],
}

# 学校中文名（用于审计日志、前端展示）
SCHOOL_NAMES: dict[str, str] = {
    "chengdian1": "电子科技大学1",
    "chengdian2": "电子科技大学2",
    "xidian": "西安电子科技大学",
    "zhongshan": "中山大学",
    "dongnan": "东南大学",
}

# 合法学校 key 集合（用于 User.school 字段校验）
VALID_SCHOOLS = set(SCHOOL_ALGORITHMS.keys())


def algorithms_for_user(user) -> Optional[list[str]]:
    """返回该用户能管理的 algorithm_id 列表。

    返回 None 表示无限制（管理员）。
    返回空列表表示该用户不能管理任何算法（无学校归属的普通用户）。
    """
    if user is None:
        return []
    if getattr(user, "role", None) == "admin":
        return None
    school = getattr(user, "school", None)
    if not school:
        return []
    return list(SCHOOL_ALGORITHMS.get(school, []))


def can_manage_algorithm(user, algorithm_id: str) -> bool:
    """该用户是否能管理指定的算法。"""
    allowed = algorithms_for_user(user)
    if allowed is None:
        return True
    return algorithm_id in allowed
