"""一次性脚本：把已存在的 admin/operator 密码重置为固定默认值。

背景：seed_data.py 早期版本会在账号不存在时随机生成密码并打印一次，
后续启动因账号已存在而跳过，导致密码"丢失"。本脚本直接更新已存在账号的
密码哈希，使其与 seed_data.py 的新固定默认值一致。

重置后的密码（满足密码策略 ≥8位、含字母和数字）：
    admin    -> Admin@2026
    operator -> Operator@2026

可通过环境变量覆盖：
    ADMIN_PASSWORD=xxx OPERATOR_PASSWORD=xxx python scripts/reset_admin_password.py

用法：
    cd backend && python scripts/reset_admin_password.py
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.database import SessionLocal  # noqa: E402
from app.core.security import hash_password, validate_password_policy  # noqa: E402
from app.models.user import User  # noqa: E402


RESET_TARGETS = [
    ("admin", "ADMIN_PASSWORD", "Admin@2026", "管理员"),
    ("operator", "OPERATOR_PASSWORD", "Operator@2026", "操作员"),
]


def main() -> int:
    db = SessionLocal()
    try:
        for username, env_key, default, label in RESET_TARGETS:
            pwd = os.getenv(env_key, "").strip() or default
            # 校验密码策略，避免写入不合法的密码
            try:
                validate_password_policy(pwd)
            except ValueError as exc:
                print(f"[error] {label}密码不合规：{exc}")
                return 2

            user = db.query(User).filter(User.username == username).first()
            if not user:
                print(f"[skip] 账号 {username} 不存在，跳过（首次运行 seed_data.py 时会创建）。")
                continue

            user.password_hash = hash_password(pwd)
            # 重置后不强制改密（默认密码已满足策略，用户可自行修改）
            user.must_change_password = False
            print(f"[ok] {label}（{username}）密码已重置为：{pwd}")
        db.commit()
        print("\n重置完成。请用新密码登录。")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
