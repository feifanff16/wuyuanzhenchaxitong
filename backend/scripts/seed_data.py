"""种子数据 — 创建默认管理员账号和示例算法记录。

管理员/操作员密码通过环境变量注入，未设置时使用固定默认值：
  - ADMIN_PASSWORD：管理员密码（默认 Admin@2026）
  - OPERATOR_PASSWORD：操作员密码（默认 Operator@2026）

默认值满足密码策略（≥8 位、含字母和数字），可用于开发/演示环境。
生产部署务必通过环境变量设置独立强密码。

用法：
  # 使用默认密码
  python scripts/seed_data.py

  # 指定密码（推荐生产环境）
  ADMIN_PASSWORD=MyStr0ng!Pass OPERATOR_PASSWORD=OpStr0ng!Pass python scripts/seed_data.py
"""

import sys
import os
import json
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.database import SessionLocal, engine, Base
from app.core.security import hash_password
from app.models.user import User
from app.models.algorithm import AlgorithmInfo

Base.metadata.create_all(bind=engine)

# 启动期轻量列迁移：create_all 不给已有表加列，这里补齐
try:
    from app.main import _lightweight_migrations
    _lightweight_migrations()
except Exception as exc:
    print(f"[warn] 轻量迁移失败（可忽略，main.py 启动时还会再跑一次）: {exc}")

db = SessionLocal()


def _resolve_password(env_key: str, default: str, label: str) -> str:
    """从环境变量读取密码，未设置则使用固定默认值。

    默认值满足密码策略（长度≥8、含字母和数字）。生产环境应通过环境变量覆盖。
    """
    pwd = os.getenv(env_key, "").strip()
    if not pwd:
        pwd = default
        print(f"[info] {label}密码未通过环境变量 {env_key} 设置，使用默认值：{pwd}")
        print(f"       生产环境请通过 {env_key} 环境变量设置独立强密码。")
    return pwd


# ── 管理员账号 ──
if not db.query(User).filter(User.username == "admin").first():
    admin_pwd = _resolve_password("ADMIN_PASSWORD", "Admin@2026", "管理员")
    db.add(User(
        username="admin",
        password_hash=hash_password(admin_pwd),
        display_name="管理员",
        role="admin",
        must_change_password=False,
    ))
    print("Created admin user")

# ── 普通用户 ──
if not db.query(User).filter(User.username == "operator").first():
    op_pwd = _resolve_password("OPERATOR_PASSWORD", "Operator@2026", "操作员")
    db.add(User(
        username="operator",
        password_hash=hash_password(op_pwd),
        display_name="操作员",
        role="user",
        must_change_password=False,
    ))
    print("Created operator user")

# ── 各学校账号（可改自己学校算法）──
# 密码统一为 SCHOOL_PASSWORD 环境变量（默认 School@2026）
school_pwd = os.getenv("SCHOOL_PASSWORD", "School@2026").strip()
SCHOOL_ACCOUNTS = [
    ("chengdian1", "电子科技大学1", "chengdian1"),
    ("chengdian2", "电子科技大学2", "chengdian2"),
    ("xidian",     "西安电子科技大学", "xidian"),
    ("zhongshan",  "中山大学", "zhongshan"),
    ("dongnan",    "东南大学（数据清洗）", "dongnan"),
]
for username, display_name, school in SCHOOL_ACCOUNTS:
    if not db.query(User).filter(User.username == username).first():
        db.add(User(
            username=username,
            password_hash=hash_password(school_pwd),
            display_name=display_name,
            role="user",
            school=school,
            must_change_password=False,
        ))
        print(f"Created school user: {username} ({display_name})")

# ── 算法记录从当前 algorithms/*/manifest.json 同步 ──
project_root = Path(__file__).resolve().parents[2]
registry_path = project_root / "algorithms" / "algorithm_registry.json"
registry = json.loads(registry_path.read_text(encoding="utf-8")) if registry_path.exists() else {}
active_by_type = {
    "clean": registry.get("active_clean"),
    "sorting": registry.get("active_sorting"),
    "recognition": registry.get("active_recognition"),
}
registry_params = registry.get("params", {})
seen_algorithm_ids = set()
for manifest_path in (project_root / "algorithms").glob("*/manifest.json"):
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        continue
    algorithm_id = manifest.get("algorithm_id")
    algorithm_type = manifest.get("algorithm_type")
    if not algorithm_id or algorithm_type not in {"clean", "sorting", "recognition"}:
        continue
    seen_algorithm_ids.add(algorithm_id)
    algo = db.query(AlgorithmInfo).filter(AlgorithmInfo.algorithm_id == algorithm_id).first()
    if not algo:
        algo = AlgorithmInfo(algorithm_id=algorithm_id)
        db.add(algo)
        print(f"Created algorithm: {manifest.get('algorithm_name', algorithm_id)}")
    params = dict(manifest.get("params", {}) or {})
    params.update(registry_params.get(algorithm_id, {}) or {})
    algo.algorithm_name = manifest.get("algorithm_name", algorithm_id)
    algo.algorithm_type = algorithm_type
    algo.version = manifest.get("version", "unknown")
    algo.entry_point = manifest.get("entry", "main.py")
    algo.input_format = manifest.get("input_format")
    algo.output_format = manifest.get("output_format")
    algo.default_config = manifest.get("default_config")
    algo.param_template = json.dumps(params, ensure_ascii=False)
    algo.enabled = manifest.get("enabled") is not False
    algo.is_default = algorithm_id == active_by_type.get(algorithm_type)
    algo.description = manifest.get("description")
    algo.plugin_path = str(manifest_path.parent)

for algo in db.query(AlgorithmInfo).all():
    manifest_path = Path(algo.plugin_path or "") / "manifest.json"
    if algo.algorithm_id not in seen_algorithm_ids and not manifest_path.exists():
        print(f"Skipped stale algorithm without manifest: {algo.algorithm_id}")

db.commit()

# ── 初始雷达型号库（幂等）──
from app.services.radar_library import ensure_initial_radar_library_from_snapshot

radar_library_seed = Path(__file__).resolve().parents[1] / "app" / "data" / "radar_library_v1_seed.json"
if radar_library_seed.exists():
    initial_library = ensure_initial_radar_library_from_snapshot(
        db,
        radar_library_seed,
    )
    print(
        f"Radar model library ready: v{initial_library.version_no} "
        f"({initial_library.model_count} models, {initial_library.status})"
    )
else:
    print(f"[warn] Radar model library seed snapshot not found: {radar_library_seed}")

db.close()
print("Seed data created successfully.")
