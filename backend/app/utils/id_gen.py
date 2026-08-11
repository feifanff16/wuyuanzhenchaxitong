"""ID 生成工具。"""

import uuid
from datetime import datetime, timezone
from app.models.base import gen_id


def generate_task_id() -> str:
    date_str = datetime.now(timezone.utc).strftime("%Y%m%d")
    uid = uuid.uuid4().hex[:6].upper()
    return f"ANALYSIS_{date_str}_{uid}"


def generate_run_id() -> str:
    date_str = datetime.now(timezone.utc).strftime("%Y%m%d")
    uid = uuid.uuid4().hex[:6].upper()
    return f"RUN_{date_str}_{uid}"


def generate_report_id() -> str:
    date_str = datetime.now(timezone.utc).strftime("%Y%m%d")
    uid = uuid.uuid4().hex[:6].upper()
    return f"REPORT_{date_str}_{uid}"


def generate_upload_id() -> str:
    return f"UPLOAD_{uuid.uuid4().hex[:12].upper()}"
