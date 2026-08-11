"""快报生成 API。"""

import json
import os
import re
import traceback
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from uuid import uuid4

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt
from docx.table import Table
from docx.text.paragraph import Paragraph
from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.auth import get_current_user, require_admin, require_task_owner
from app.core.config import settings
from app.models.emitter import EmitterInfo
from app.models.result import RecognitionResult, SortingResult
from app.models.user import User
from app.models.task import Task
from app.models.report import ReportRecord
from app.schemas.report import ReportGenerateRequest, ReportTemplateItem, ReportResponse, ReportPreviewResponse, ReportGenerateResponse, ReportListResponse, ReportTemplateListResponse
from app.utils.storage import copy_upload_limited, ensure_task_dirs, safe_child_path, safe_upload_name

router = APIRouter(prefix="/api", tags=["快报"])

TEMPLATE_EXTENSIONS = {".docx"}
MAX_TEMPLATE_SIZE_BYTES = 20 * 1024 * 1024
PLACEHOLDER_PATTERN = re.compile(r"\{\{[^{}\r\n]{1,64}\}\}")
DEFAULT_TEMPLATE_ID = "template_default"
DEFAULT_PLACEHOLDERS = [
    "{{分析名称}}", "{{分析编号}}", "{{侦察时间}}", "{{数据来源}}",
    "{{数据总量}}", "{{有效脉冲数}}", "{{发现辐射源数量}}", "{{识别目标数量}}",
    "{{重点目标列表}}", "{{分选结果统计表}}", "{{识别结果统计表}}",
    "{{历史比对结论}}", "{{综合判断结论}}",
    "{{图_RF_TOA}}", "{{图_分选结果}}", "{{图_目标参数分布}}",
]


def _template_root() -> Path:
    root = Path(settings.STORAGE_ROOT) / "report_templates"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _template_files_dir() -> Path:
    root = _template_root() / "files"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _default_template_path() -> Path:
    return _template_files_dir() / f"{DEFAULT_TEMPLATE_ID}.docx"


def _template_registry_path() -> Path:
    return _template_root() / "templates.json"


def _create_default_template_docx(path: Path) -> None:
    doc = Document()
    _set_doc_style(doc)
    title = doc.add_heading("无源侦察数据分析快报", level=0)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph("{{分析名称}}")
    doc.add_heading("一、任务基本情况", level=1)
    _add_table(doc, ["项目", "内容"], [
        ["分析编号", "{{分析编号}}"],
        ["侦察时间", "{{侦察时间}}"],
        ["数据来源", "{{数据来源}}"],
        ["任务区域", "{{任务区域}}"],
        ["生成时间", "{{生成时间}}"],
    ])
    doc.add_heading("二、数据处理情况", level=1)
    _add_table(doc, ["指标", "说明"], [
        ["数据总量", "{{数据总量}}"],
        ["有效脉冲数", "{{有效脉冲数}}"],
        ["发现辐射源数量", "{{发现辐射源数量}}"],
        ["识别目标数量", "{{识别目标数量}}"],
    ])
    doc.add_heading("三、辐射源识别结果", level=1)
    doc.add_paragraph("{{识别结果统计表}}")
    doc.add_heading("四、目标库更新情况", level=1)
    doc.add_paragraph("{{重点目标列表}}")
    doc.add_heading("五、综合判断结论", level=1)
    doc.add_paragraph("{{综合判断结论}}")
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)


def _ensure_default_template_file() -> Path:
    path = _default_template_path()
    if not path.exists():
        _create_default_template_docx(path)
    return path


def _default_template_item(default_id: str = DEFAULT_TEMPLATE_ID, *, meta: dict | None = None) -> dict:
    file_path = _ensure_default_template_file()
    if meta and meta.get("file_path"):
        file_path = Path(meta["file_path"])
    if not file_path.exists():
        _create_default_template_docx(file_path)
    uploaded_at = None
    if meta and meta.get("uploaded_at"):
        uploaded_at = meta.get("uploaded_at")
    else:
        try:
            uploaded_at = datetime.fromtimestamp(file_path.stat().st_mtime, tz=timezone.utc).isoformat()
        except OSError:
            uploaded_at = None
    return {
        "template_id": DEFAULT_TEMPLATE_ID,
        "template_name": (meta or {}).get("template_name") or "默认侦察快报模板",
        "description": (meta or {}).get("description") or "标准侦察快报格式（系统默认，可编辑）",
        "file_path": str(file_path),
        "placeholders": (meta or {}).get("placeholders") or _extract_docx_placeholders(file_path) or DEFAULT_PLACEHOLDERS,
        "is_default": default_id == DEFAULT_TEMPLATE_ID,
        "builtin": False,
        "system_default": True,
        "uploaded_at": uploaded_at,
        "uploaded_by": (meta or {}).get("uploaded_by") or "system",
        "file_size": file_path.stat().st_size if file_path.exists() else None,
    }


def _load_template_registry() -> dict:
    path = _template_registry_path()
    if not path.exists():
        return {"default_template_id": DEFAULT_TEMPLATE_ID, "default_template": None, "templates": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"default_template_id": DEFAULT_TEMPLATE_ID, "default_template": None, "templates": []}
    if not isinstance(data, dict):
        return {"default_template_id": DEFAULT_TEMPLATE_ID, "default_template": None, "templates": []}
    templates = data.get("templates")
    return {
        "default_template_id": data.get("default_template_id") or DEFAULT_TEMPLATE_ID,
        "default_template": data.get("default_template") if isinstance(data.get("default_template"), dict) else None,
        "templates": templates if isinstance(templates, list) else [],
    }


def _save_template_registry(data: dict) -> None:
    path = _template_registry_path()
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    temp = path.with_suffix(".json.tmp")
    temp.write_text(payload, encoding="utf-8")
    temp.replace(path)


def _list_template_dicts() -> list[dict]:
    registry = _load_template_registry()
    default_id = registry.get("default_template_id") or DEFAULT_TEMPLATE_ID
    items = [_default_template_item(default_id, meta=registry.get("default_template"))]
    for item in registry.get("templates", []):
        if not isinstance(item, dict) or not item.get("template_id"):
            continue
        current = dict(item)
        current["is_default"] = current.get("template_id") == default_id
        current["builtin"] = False
        file_path = current.get("file_path")
        if file_path and os.path.exists(file_path):
            current["file_size"] = os.path.getsize(file_path)
        items.append(current)
    return items


def _get_template(template_id: str) -> dict:
    for item in _list_template_dicts():
        if item["template_id"] == template_id:
            return item
    raise HTTPException(404, "模板不存在")


def _persist_template_metadata(template_id: str, updates: dict) -> dict:
    registry = _load_template_registry()
    if template_id == DEFAULT_TEMPLATE_ID:
        current = _default_template_item(registry.get("default_template_id") or DEFAULT_TEMPLATE_ID, meta=registry.get("default_template"))
        current.update(updates)
        current["template_id"] = DEFAULT_TEMPLATE_ID
        current["system_default"] = True
        current["builtin"] = False
        current["is_default"] = registry.get("default_template_id", DEFAULT_TEMPLATE_ID) == DEFAULT_TEMPLATE_ID
        registry["default_template"] = current
        _save_template_registry(registry)
        return current

    templates = registry.get("templates", [])
    for index, item in enumerate(templates):
        if item.get("template_id") == template_id:
            updated = dict(item)
            updated.update(updates)
            templates[index] = updated
            registry["templates"] = templates
            _save_template_registry(registry)
            return {
                **updated,
                "is_default": registry.get("default_template_id") == template_id,
                "builtin": False,
                "system_default": False,
            }
    raise HTTPException(404, "模板不存在")


def _extract_docx_placeholders(path: Path) -> list[str]:
    try:
        doc = Document(path)
    except Exception as exc:
        raise HTTPException(400, "模板文件不是有效的 docx 文档") from exc
    found: set[str] = set()
    for paragraph in doc.paragraphs:
        found.update(PLACEHOLDER_PATTERN.findall(paragraph.text or ""))
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    found.update(PLACEHOLDER_PATTERN.findall(paragraph.text or ""))
    return sorted(found)


def _docx_to_editable_text(path: Path) -> str:
    try:
        doc = Document(path)
    except Exception as exc:
        raise HTTPException(400, "无法解析快报 Word 文件") from exc
    blocks: list[str] = []
    for block in doc.iter_inner_content():
        if isinstance(block, Paragraph):
            text = block.text.strip()
            if text:
                blocks.append(text)
        elif isinstance(block, Table):
            table_lines: list[str] = []
            for row in block.rows:
                cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
                table_lines.append(" | ".join(cells))
            if table_lines:
                blocks.append("\n".join(table_lines))
    return "\n\n".join(blocks)


def _editable_text_to_docx(text: str, path: Path) -> None:
    if len(text.encode("utf-8")) > 2 * 1024 * 1024:
        raise HTTPException(413, "快报正文过大")
    doc = Document()
    _set_doc_style(doc)
    for block in re.split(r"\n\s*\n", text.strip()):
        block = block.strip()
        if not block:
            continue
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) >= 2 and all("|" in line for line in lines):
            rows = [[cell.strip() for cell in line.split("|")] for line in lines]
            col_count = max(len(row) for row in rows)
            table = doc.add_table(rows=0, cols=col_count)
            table.style = "Table Grid"
            for row in rows:
                cells = table.add_row().cells
                for index in range(col_count):
                    cells[index].text = row[index] if index < len(row) else ""
        else:
            for line in lines or [block]:
                doc.add_paragraph(line)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)

def _now() -> datetime:
    return datetime.now(timezone.utc)

def _ensure_task_access(task: Task, user: User) -> None:
    """校验当前用户是否有权操作该任务。管理员可访问全部，普通用户只能访问自己创建的。"""
    if user.role != "admin" and task.created_by != user.user_id:
        raise HTTPException(403, "无权操作该任务")

def _ensure_report_access(db: Session, user: User, report_id: str) -> ReportRecord:
    """校验报告访问权限，返回 ReportRecord。"""
    report = db.query(ReportRecord).filter(ReportRecord.report_id == report_id).first()
    if not report:
        raise HTTPException(404, "报告不存在")
    task = db.query(Task).filter(Task.task_id == report.task_id).first()
    if not task:
        raise HTTPException(404, "关联任务不存在")
    _ensure_task_access(task, user)
    return report

def _format_dt(value: datetime | None) -> str:
    if not value:
        return "-"
    return value.strftime("%Y-%m-%d %H:%M:%S")

def _set_doc_style(doc: Document) -> None:
    style = doc.styles["Normal"]
    # 字体栈：Windows 用雅黑，麒麟 V10/Linux 用 Noto CJK 或文泉驿；python-docx 只支持单字体，
    # 选一个跨平台友好的——若部署机无此字体，Word 会自动 fallback 到系统默认中文字体。
    style.font.name = "Microsoft YaHei"
    style.font.size = Pt(10.5)

def _add_table(doc: Document, headers: list[str], rows: list[list[str]]) -> None:
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    for idx, header in enumerate(headers):
        table.rows[0].cells[idx].text = header
    for row in rows:
        cells = table.add_row().cells
        for idx, value in enumerate(row):
            cells[idx].text = str(value if value is not None else "-")

def _collect_report_issues(db: Session, task: Task) -> list[str]:
    issues: list[str] = []
    if task.status != "completed":
        issues.append(f"任务状态为 {task.status or '未知'}，分析尚未完整完成。")
    sorting_total = db.query(SortingResult).filter(SortingResult.task_id == task.task_id).count()
    recognition_total = db.query(RecognitionResult).filter(RecognitionResult.task_id == task.task_id).count()
    if sorting_total == 0:
        issues.append("缺少分选结果，数据处理情况中的分选脉冲数可能为 0。")
    if recognition_total == 0:
        issues.append("缺少识别结果，辐射源识别章节将以空结果输出。")
    if not task.data_source:
        issues.append("缺少数据来源信息。")
    if not task.task_time:
        issues.append("缺少侦察时间信息。")
    return issues


def _report_placeholder_context(db: Session, task: Task, issues: list[str] | None = None) -> dict[str, str]:
    sorting_total = db.query(SortingResult).filter(SortingResult.task_id == task.task_id).count()
    recognition_results = db.query(RecognitionResult).filter(RecognitionResult.task_id == task.task_id).all()
    matched_count = sum(
        1
        for r in recognition_results
        if r.matched_target_id and not r.matched_target_id.startswith(f"EM_{task.task_id}_")
    )
    new_count = max(0, len(recognition_results) - matched_count)
    target_lines = [
        f"{r.emitter_cluster_id or '-'}：{r.emitter_type or '未知'}，频率 {r.frequency_range_MHz or '-'} MHz，"
        f"脉宽 {r.pw_range_us or '-'} μs，DOA {r.doa_range_deg or '-'}°，置信度 {(r.confidence or 0) * 100:.0f}%"
        for r in recognition_results[:20]
    ]
    sorting_summary = "\n".join([
        f"分选脉冲数：{sorting_total}",
        f"发现辐射源数：{len(recognition_results)}",
        f"历史匹配数：{matched_count}",
        f"疑似新目标数：{new_count}",
    ])
    recognition_summary = "\n".join(target_lines) if target_lines else "暂无识别结果。"
    conclusion = (
        f"本次任务共完成 {sorting_total} 条脉冲分选，发现并识别 {len(recognition_results)} 个辐射源。"
        if recognition_results else "本次任务未形成有效识别目标，建议复核输入数据和识别规则。"
    )
    if issues:
        conclusion += "\n不完整项：" + "；".join(issues)

    return {
        "{{分析名称}}": task.task_name or "-",
        "{{分析编号}}": task.task_id,
        "{{侦察时间}}": _format_dt(task.task_time),
        "{{数据来源}}": task.data_source or "-",
        "{{任务区域}}": task.task_area or "-",
        "{{生成时间}}": _format_dt(_now()),
        "{{数据总量}}": str(sorting_total),
        "{{有效脉冲数}}": str(sorting_total),
        "{{发现辐射源数量}}": str(len(recognition_results)),
        "{{识别目标数量}}": str(len(recognition_results)),
        "{{历史匹配数}}": str(matched_count),
        "{{疑似新目标数}}": str(new_count),
        "{{重点目标列表}}": "\n".join(target_lines[:8]) if target_lines else "暂无重点目标。",
        "{{分选结果统计表}}": sorting_summary,
        "{{识别结果统计表}}": recognition_summary,
        "{{历史比对结论}}": f"历史匹配 {matched_count} 个，疑似新目标 {new_count} 个。",
        "{{综合判断结论}}": conclusion,
        "{{图_RF_TOA}}": "图_RF_TOA（请在模板中预留图片位置，当前版本以文字占位输出）",
        "{{图_分选结果}}": "图_分选结果（请在模板中预留图片位置，当前版本以文字占位输出）",
        "{{图_目标参数分布}}": "图_目标参数分布（请在模板中预留图片位置，当前版本以文字占位输出）",
    }


def _replace_placeholders_in_paragraph(paragraph: Paragraph, context: dict[str, str]) -> None:
    text = paragraph.text
    replaced = text
    for key, value in context.items():
        replaced = replaced.replace(key, value)
    if replaced != text:
        paragraph.text = replaced


def _build_report_from_uploaded_template(
    db: Session,
    task: Task,
    template_path: Path,
    report_path: Path,
    issues: list[str] | None = None,
) -> None:
    doc = Document(template_path)
    context = _report_placeholder_context(db, task, issues)
    for paragraph in doc.paragraphs:
        _replace_placeholders_in_paragraph(paragraph, context)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    _replace_placeholders_in_paragraph(paragraph, context)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(report_path)


def _build_report_docx(db: Session, task: Task, report_path: Path, issues: list[str] | None = None) -> None:
    sorting_total = db.query(SortingResult).filter(SortingResult.task_id == task.task_id).count()
    recognition_results = db.query(RecognitionResult).filter(RecognitionResult.task_id == task.task_id).all()
    target_ids = [r.matched_target_id for r in recognition_results if r.matched_target_id]
    emitters = db.query(EmitterInfo).filter(EmitterInfo.emitter_id.in_(target_ids)).all() if target_ids else []
    matched_count = sum(1 for r in recognition_results if r.matched_target_id and not r.matched_target_id.startswith(f"EM_{task.task_id}_"))
    new_count = max(0, len(recognition_results) - matched_count)

    doc = Document()
    _set_doc_style(doc)
    title = doc.add_heading("无源侦察数据分析快报", level=0)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER

    if issues:
        doc.add_heading("生成状态说明", level=1)
        doc.add_paragraph("本快报为不完整/缺失项标记版本，以下内容需要补充或复核：")
        for issue in issues:
            doc.add_paragraph(issue, style=None)

    doc.add_heading("一、任务基本情况", level=1)
    _add_table(doc, ["项目", "内容"], [
        ["分析编号", task.task_id],
        ["分析名称", task.task_name],
        ["侦察时间", _format_dt(task.task_time)],
        ["数据来源", task.data_source or "-"],
        ["任务区域", task.task_area or "-"],
        ["生成时间", _format_dt(_now())],
    ])

    doc.add_heading("二、数据处理情况", level=1)
    _add_table(doc, ["指标", "数量"], [
        ["分选脉冲数", str(sorting_total)],
        ["发现辐射源数", str(len(recognition_results))],
        ["识别目标数", str(len(recognition_results))],
        ["历史匹配数", str(matched_count)],
        ["疑似新目标数", str(new_count)],
    ])

    doc.add_heading("三、辐射源识别结果", level=1)
    if recognition_results:
        _add_table(doc, ["辐射源", "类型", "雷达体制", "工作模式", "频率(MHz)", "脉宽(μs)", "DOA(°)", "置信度"], [
            [
                r.emitter_cluster_id,
                r.emitter_type,
                r.radar_type,
                r.work_mode,
                r.frequency_range_MHz,
                r.pw_range_us,
                r.doa_range_deg,
                f"{(r.confidence or 0) * 100:.0f}%",
            ]
            for r in recognition_results[:20]
        ])
    else:
        doc.add_paragraph("暂无识别结果。")

    doc.add_heading("四、目标库更新情况", level=1)
    if emitters:
        _add_table(doc, ["目标ID", "目标名称", "类型", "出现次数", "最近出现"], [
            [
                e.emitter_id,
                e.emitter_name,
                e.emitter_type,
                str(e.appear_count or 0),
                _format_dt(e.last_seen_at),
            ]
            for e in emitters[:20]
        ])
    else:
        doc.add_paragraph("本次未关联或新增目标库记录。")

    doc.add_heading("五、综合判断结论", level=1)
    if recognition_results:
        top = recognition_results[0]
        doc.add_paragraph(
            f"本次任务共完成 {sorting_total} 条脉冲分选，发现并识别 {len(recognition_results)} 个辐射源。"
            f"主要目标为 {top.emitter_cluster_id}，识别类型为 {top.emitter_type or '未知'}，"
            f"频率范围 {top.frequency_range_MHz or '-'} MHz，脉宽范围 {top.pw_range_us or '-'} μs。"
        )
    else:
        doc.add_paragraph("本次任务未形成有效识别目标，建议复核输入数据和识别规则。")

    report_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(report_path)

def _build_failure_report_docx(task: Task, report_path: Path, error_message: str, issues: list[str]) -> None:
    doc = Document()
    _set_doc_style(doc)
    title = doc.add_heading("无源侦察数据分析快报（生成异常不完整版）", level=0)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph("快报生成过程中发生异常，系统已输出当前可用信息，缺失项如下。")
    doc.add_heading("一、异常提示", level=1)
    doc.add_paragraph(error_message)
    doc.add_heading("二、缺失或不完整内容", level=1)
    for issue in issues or ["报告正文生成失败，部分章节缺失。"]:
        doc.add_paragraph(issue)
    doc.add_heading("三、任务基本信息", level=1)
    _add_table(doc, ["项目", "内容"], [
        ["分析编号", task.task_id],
        ["分析名称", task.task_name or "-"],
        ["任务状态", task.status or "-"],
        ["数据来源", task.data_source or "-"],
        ["任务区域", task.task_area or "-"],
        ["生成时间", _format_dt(_now())],
    ])
    report_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(report_path)

def _report_response(record: ReportRecord) -> dict:
    file_size = os.path.getsize(record.report_path) if record.report_path and os.path.exists(record.report_path) else None
    return {
        "report_id": record.report_id,
        "task_id": record.task_id,
        "template_id": record.template_id,
        "report_name": record.report_name,
        "report_path": record.report_path,
        "generated_by": record.generated_by,
        "generated_at": record.generated_at,
        "status": record.status,
        "file_size": file_size,
    }

@router.get("/report-templates", response_model=ReportTemplateListResponse)
def list_templates(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return {"templates": [ReportTemplateItem(**item) for item in _list_template_dicts()]}


@router.post("/report-templates", response_model=ReportTemplateItem, status_code=201)
def create_template(
    template_name: str = Form(...),
    description: str = Form(""),
    content: str = Form(""),
    file: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    name = template_name.strip()
    if not name:
        raise HTTPException(400, "模板名称不能为空")

    template_id = f"tpl_{uuid4().hex[:12].upper()}"
    target_name = f"{template_id}.docx"
    target_path = safe_child_path(_template_files_dir(), target_name)
    try:
        if content.strip():
            _editable_text_to_docx(content, target_path)
            placeholders = _extract_docx_placeholders(target_path)
            size = target_path.stat().st_size
        elif file is not None and file.filename:
            try:
                original_name = safe_upload_name(file.filename or "template.docx", TEMPLATE_EXTENSIONS)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            target_path = safe_child_path(_template_files_dir(), f"{template_id}_{original_name}")
            size = copy_upload_limited(file.file, target_path, MAX_TEMPLATE_SIZE_BYTES)
            placeholders = _extract_docx_placeholders(target_path)
        else:
            raise HTTPException(400, "模板正文不能为空")
    except HTTPException:
        target_path.unlink(missing_ok=True)
        raise
    except ValueError as exc:
        target_path.unlink(missing_ok=True)
        raise HTTPException(413 if str(exc) == "文件过大" else 400, str(exc)) from exc

    registry = _load_template_registry()
    item = {
        "template_id": template_id,
        "template_name": name,
        "description": description.strip() or None,
        "file_path": str(target_path),
        "placeholders": placeholders,
        "uploaded_at": _now().isoformat(),
        "uploaded_by": user.user_id,
        "file_size": size,
    }
    registry.setdefault("templates", []).append(item)
    if not registry.get("default_template_id"):
        registry["default_template_id"] = DEFAULT_TEMPLATE_ID
    _save_template_registry(registry)
    return ReportTemplateItem(**{**item, "is_default": False, "builtin": False})


@router.put("/report-templates/{template_id}", response_model=ReportTemplateItem)
def update_template(
    template_id: str,
    template_name: str = Form(...),
    description: str = Form(""),
    file: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    name = template_name.strip()
    if not name:
        raise HTTPException(400, "模板名称不能为空")
    registry = _load_template_registry()
    if template_id == DEFAULT_TEMPLATE_ID:
        default_meta = dict(registry.get("default_template") or _default_template_item())
        default_meta["template_name"] = name
        default_meta["description"] = description.strip() or None
        default_path = _ensure_default_template_file()
        if file is not None and file.filename:
            try:
                original_name = safe_upload_name(file.filename, TEMPLATE_EXTENSIONS)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            try:
                size = copy_upload_limited(file.file, default_path, MAX_TEMPLATE_SIZE_BYTES)
                placeholders = _extract_docx_placeholders(default_path)
            except HTTPException:
                default_path.unlink(missing_ok=True)
                raise
            except ValueError as exc:
                default_path.unlink(missing_ok=True)
                raise HTTPException(413 if str(exc) == "文件过大" else 400, str(exc)) from exc
            default_meta["file_path"] = str(default_path)
            default_meta["placeholders"] = placeholders
            default_meta["file_size"] = size
            default_meta["uploaded_at"] = _now().isoformat()
            default_meta["uploaded_by"] = user.user_id
        else:
            default_meta["uploaded_at"] = _now().isoformat()
            default_meta["uploaded_by"] = user.user_id
            if not default_path.exists():
                _create_default_template_docx(default_path)
            default_meta["file_path"] = str(default_path)
            default_meta["placeholders"] = _extract_docx_placeholders(default_path)
            default_meta["file_size"] = default_path.stat().st_size
        default_meta["is_default"] = True
        default_meta["builtin"] = False
        default_meta["system_default"] = True
        registry["default_template"] = default_meta
        if not registry.get("default_template_id"):
            registry["default_template_id"] = DEFAULT_TEMPLATE_ID
        _save_template_registry(registry)
        return ReportTemplateItem(**default_meta)
    templates = registry.get("templates", [])
    for index, item in enumerate(templates):
        if item.get("template_id") != template_id:
            continue
        updated = dict(item)
        updated["template_name"] = name
        updated["description"] = description.strip() or None
        if file is not None and file.filename:
            try:
                original_name = safe_upload_name(file.filename, TEMPLATE_EXTENSIONS)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            target_name = f"{template_id}_{uuid4().hex[:8]}_{original_name}"
            target_path = safe_child_path(_template_files_dir(), target_name)
            try:
                size = copy_upload_limited(file.file, target_path, MAX_TEMPLATE_SIZE_BYTES)
                placeholders = _extract_docx_placeholders(target_path)
            except HTTPException:
                target_path.unlink(missing_ok=True)
                raise
            except ValueError as exc:
                target_path.unlink(missing_ok=True)
                raise HTTPException(413 if str(exc) == "文件过大" else 400, str(exc)) from exc
            old_path = updated.get("file_path")
            if old_path:
                try:
                    Path(old_path).unlink(missing_ok=True)
                except OSError:
                    pass
            updated["file_path"] = str(target_path)
            updated["placeholders"] = placeholders
            updated["file_size"] = size
        updated["uploaded_at"] = _now().isoformat()
        updated["uploaded_by"] = user.user_id
        templates[index] = updated
        registry["templates"] = templates
        _save_template_registry(registry)
        return ReportTemplateItem(**{
            **updated,
            "is_default": registry.get("default_template_id") == template_id,
            "builtin": False,
        })
    raise HTTPException(404, "模板不存在")


@router.put("/report-templates/{template_id}/default", response_model=ReportTemplateItem)
def set_default_template(
    template_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    item = _get_template(template_id)
    registry = _load_template_registry()
    registry["default_template_id"] = template_id
    if template_id == DEFAULT_TEMPLATE_ID:
        registry["default_template"] = {**item, "system_default": True, "builtin": False}
    _save_template_registry(registry)
    return ReportTemplateItem(**{**item, "is_default": True, "system_default": template_id == DEFAULT_TEMPLATE_ID})


@router.delete("/report-templates/{template_id}")
def delete_template(
    template_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    if template_id == DEFAULT_TEMPLATE_ID:
        default_path = _ensure_default_template_file()
        _create_default_template_docx(default_path)
        registry = _load_template_registry()
        registry["default_template"] = {
            **_default_template_item(),
            "uploaded_at": _now().isoformat(),
            "uploaded_by": "system",
        }
        registry["default_template_id"] = DEFAULT_TEMPLATE_ID
        _save_template_registry(registry)
        return {"message": "默认模板已恢复为系统初始版本"}
    registry = _load_template_registry()
    remaining: list[dict] = []
    deleted: dict | None = None
    for item in registry.get("templates", []):
        if item.get("template_id") == template_id:
            deleted = item
        else:
            remaining.append(item)
    if not deleted:
        raise HTTPException(404, "模板不存在")
    file_path = deleted.get("file_path")
    if file_path:
        try:
            Path(file_path).unlink(missing_ok=True)
        except OSError:
            pass
    registry["templates"] = remaining
    if registry.get("default_template_id") == template_id:
        registry["default_template_id"] = DEFAULT_TEMPLATE_ID
    _save_template_registry(registry)
    return {"message": "模板已删除"}


@router.get("/report-templates/{template_id}/editable")
def get_editable_template(
    template_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    item = _get_template(template_id)
    file_path = item.get("file_path")
    if not file_path or not os.path.exists(file_path):
        raise HTTPException(404, "模板文件不存在")
    return {
        "template_id": item["template_id"],
        "template_name": item.get("template_name") or "",
        "description": item.get("description") or "",
        "content": _docx_to_editable_text(Path(file_path)),
        "placeholders": item.get("placeholders") or [],
    }


@router.put("/report-templates/{template_id}/editable", response_model=ReportTemplateItem)
def save_editable_template(
    template_id: str,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    item = _get_template(template_id)
    file_path = item.get("file_path")
    if not file_path:
        raise HTTPException(404, "模板文件不存在")
    path = Path(file_path)
    if not path.exists() and template_id == DEFAULT_TEMPLATE_ID:
        path = _ensure_default_template_file()
    if not path.exists():
        raise HTTPException(404, "模板文件不存在")

    content = str(payload.get("content") or "").strip()
    if not content:
        raise HTTPException(400, "模板正文不能为空")
    template_name = str(payload.get("template_name") or item.get("template_name") or "").strip()
    if not template_name:
        raise HTTPException(400, "模板名称不能为空")
    description = str(payload.get("description") or "").strip()

    backup = path.with_suffix(path.suffix + ".bak")
    try:
        backup.write_bytes(path.read_bytes())
    except OSError:
        pass
    _editable_text_to_docx(content, path)
    placeholders = _extract_docx_placeholders(path)
    updated = _persist_template_metadata(
        template_id,
        {
            "template_name": template_name,
            "description": description or None,
            "file_path": str(path),
            "placeholders": placeholders,
            "uploaded_at": _now().isoformat(),
            "uploaded_by": user.user_id,
            "file_size": path.stat().st_size,
        },
    )
    return ReportTemplateItem(**updated)


@router.get("/report-templates/{template_id}/download")
def download_template(template_id: str, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    item = _get_template(template_id)
    file_path = item.get("file_path")
    if not file_path or not os.path.exists(file_path):
        if template_id == DEFAULT_TEMPLATE_ID:
            file_path = str(_ensure_default_template_file())
        else:
            raise HTTPException(404, "模板文件不存在")
    return FileResponse(
        file_path,
        filename=f"{item.get('template_name') or template_id}.docx",
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )

@router.get("/tasks/{task_id}/reports/preview", response_model=ReportPreviewResponse)
def preview_report(task_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = db.query(Task).filter(Task.task_id == task_id).first()
    if not task:
        raise HTTPException(404, "分析任务不存在")
    _ensure_task_access(task, user)

    sorting_total = db.query(SortingResult).filter(SortingResult.task_id == task_id).count()
    recognition_results = db.query(RecognitionResult).filter(RecognitionResult.task_id == task_id).all()
    target_ids = [r.matched_target_id for r in recognition_results if r.matched_target_id]
    matched_count = sum(1 for r in recognition_results if r.matched_target_id and not r.matched_target_id.startswith(f"EM_{task_id}_"))
    new_count = max(0, len(recognition_results) - matched_count)
    issues = _collect_report_issues(db, task)

    sections = [
        {
            "title": "一、任务基本情况",
            "items": [
                f"分析编号：{task.task_id}",
                f"分析名称：{task.task_name or '-'}",
                f"任务状态：{task.status}",
                f"数据来源：{task.data_source or '-'}",
            ],
        },
        {
            "title": "二、数据处理情况",
            "items": [
                f"分选脉冲数：{sorting_total}",
                f"发现辐射源数：{len(recognition_results)}",
                f"历史匹配数：{matched_count}",
                f"疑似新目标数：{new_count}",
            ],
        },
        {
            "title": "三、辐射源识别结果",
            "items": [
                f"{r.emitter_cluster_id or '-'}：{r.emitter_type or '未知'}，频率 {r.frequency_range_MHz or '-'} MHz，脉宽 {r.pw_range_us or '-'} μs，置信度 {(r.confidence or 0) * 100:.0f}%"
                for r in recognition_results[:8]
            ] or ["暂无识别结果。请先完成一键分析。"],
        },
        {
            "title": "四、目标库更新情况",
            "items": [
                f"关联目标记录：{len(target_ids)}",
                "报告生成后将写入 Word 快报，可通过下载按钮查看完整文档。",
            ],
        },
    ]
    return {
        "task_id": task_id,
        "can_generate": True,
        "is_complete": task.status == "completed" and not issues,
        "issues": issues,
        "sections": sections,
    }

@router.post("/tasks/{task_id}/reports/generate", response_model=ReportGenerateResponse, status_code=202)
def generate_report(task_id: str, data: ReportGenerateRequest = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = db.query(Task).filter(Task.task_id == task_id).first()
    if not task:
        raise HTTPException(404, "分析任务不存在")
    _ensure_task_access(task, user)

    requested_template_id = data.template_id if data else ""
    template_id = requested_template_id or (_load_template_registry().get("default_template_id") or DEFAULT_TEMPLATE_ID)
    template = _get_template(template_id)
    generated_at = _now()
    report_name = f"{task.task_id}_侦察快报_{generated_at.strftime('%Y%m%d_%H%M%S')}.docx"
    report_path = Path(ensure_task_dirs(task_id)["reports"]) / report_name
    issues = _collect_report_issues(db, task)
    report_status = "partial" if issues else "completed"
    message = "报告生成完成" if not issues else "报告已生成，但存在不完整或缺失内容，请查看快报首页说明"

    try:
        if template.get("builtin"):
            _build_report_docx(db, task, report_path, issues)
        else:
            template_path = Path(template.get("file_path") or "")
            if not template_path.exists():
                raise FileNotFoundError("模板文件不存在")
            _build_report_from_uploaded_template(db, task, template_path, report_path, issues)
    except Exception as exc:
        issue_text = f"生成正文失败：{type(exc).__name__}: {exc}"
        issues = [issue_text, *issues]
        report_status = "partial"
        message = "快报生成过程中发生异常，已输出不完整快报并标记缺失项"
        _build_failure_report_docx(task, report_path, issue_text, issues)
        trace_dir = Path(ensure_task_dirs(task_id)["reports"])
        (trace_dir / f"{report_path.stem}_error.txt").write_text(traceback.format_exc(), encoding="utf-8")

    record = ReportRecord(
        task_id=task_id,
        template_id=template_id,
        report_name=report_name,
        report_path=str(report_path),
        generated_by=user.user_id,
        generated_at=generated_at,
        status=report_status,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return {"task_id": task_id, "status": report_status, "message": message, "issues": issues, "report": _report_response(record)}

@router.get("/tasks/{task_id}/reports", response_model=ReportListResponse)
def list_task_reports(task_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user), _owner: User = Depends(require_task_owner())):
    reports = db.query(ReportRecord).filter(ReportRecord.task_id == task_id).order_by(ReportRecord.generated_at.desc()).all()
    return {"reports": [_report_response(r) for r in reports]}


@router.get("/reports/{report_id}/editable")
def get_editable_report(report_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    report = _ensure_report_access(db, user, report_id)
    if not report.report_path or not os.path.exists(report.report_path):
        raise HTTPException(404, "报告文件不存在")
    return {
        "report_id": report.report_id,
        "report_name": report.report_name,
        "content": _docx_to_editable_text(Path(report.report_path)),
    }


@router.put("/reports/{report_id}/editable", response_model=ReportResponse)
def save_editable_report(
    report_id: str,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    report = _ensure_report_access(db, user, report_id)
    if not report.report_path:
        raise HTTPException(404, "报告文件不存在")
    content = str(payload.get("content") or "").strip()
    if not content:
        raise HTTPException(400, "快报正文不能为空")
    path = Path(report.report_path)
    if path.exists():
        backup = path.with_suffix(path.suffix + ".bak")
        try:
            backup.write_bytes(path.read_bytes())
        except OSError:
            pass
    _editable_text_to_docx(content, path)
    report.status = "edited" if report.status == "completed" else f"{report.status or 'partial'}_edited"
    db.commit()
    db.refresh(report)
    return _report_response(report)


@router.get("/reports/{report_id}/download")
def download_report(report_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    report = _ensure_report_access(db, user, report_id)
    if not report or not report.report_path:
        raise HTTPException(404, "报告文件不存在")
    if not os.path.exists(report.report_path):
        raise HTTPException(404, "报告文件不存在")
    return FileResponse(report.report_path, filename=report.report_name, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")

def _render_report_html(report, *, with_toolbar: bool = True) -> str:
    """把 docx 渲染成完整 HTML 页面。供 print 和 pdf 端点共用。"""
    content_blocks: list[str] = []
    try:
        doc = Document(report.report_path)
        for block in doc.iter_inner_content():
            if isinstance(block, Paragraph):
                text = block.text.strip()
                if text:
                    content_blocks.append(f"<p>{escape(text)}</p>")
            elif isinstance(block, Table):
                rows: list[str] = []
                for row_index, row in enumerate(block.rows):
                    tag = "th" if row_index == 0 else "td"
                    cells = "".join(
                        f"<{tag}>{escape(cell.text.strip())}</{tag}>"
                        for cell in row.cells
                    )
                    rows.append(f"<tr>{cells}</tr>")
                if rows:
                    content_blocks.append(f"<table>{''.join(rows)}</table>")
    except Exception:
        content_blocks = [
            f"<p>{escape(f'报告文件：{report.report_name}')}</p>",
            "<p>无法解析 Word 内容，请下载原文件查看。</p>",
        ]

    body = "\n".join(content_blocks)
    toolbar_html = """
  <div class="toolbar">
    <button onclick="window.print()">打印 / 另存为 PDF</button>
    <span style="margin-left:12px;color:#64748b">在打印对话框中选择“另存为 PDF”即可输出 PDF 文件。</span>
  </div>""" if with_toolbar else ""
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <title>{escape(report.report_name or '侦察快报')}</title>
  <style>
    body {{ font-family: 'Microsoft YaHei', '微软雅黑', 'Noto Sans CJK SC', 'WenQuanYi Zen Hei', 'WenQuanYi Micro Hei', sans-serif; margin: 32px; color: #111827; }}
    .toolbar {{ position: sticky; top: 0; background: #fff; padding: 8px 0 16px; border-bottom: 1px solid #e5e7eb; }}
    button {{ background: #2563eb; color: white; border: 0; border-radius: 6px; padding: 8px 14px; cursor: pointer; }}
    p {{ line-height: 1.75; margin: 8px 0; }}
    table {{ width: 100%; border-collapse: collapse; margin: 12px 0 18px; font-size: 13px; }}
    th, td {{ border: 1px solid #cbd5e1; padding: 7px 9px; text-align: left; vertical-align: top; }}
    th {{ background: #f1f5f9; font-weight: 600; }}
    @media print {{ .toolbar {{ display: none; }} body {{ margin: 18mm; }} }}
  </style>
</head>
<body>
{toolbar_html}
  {body}
</body>
</html>"""

@router.get("/reports/{report_id}/print")
def print_report(report_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    report = _ensure_report_access(db, user, report_id)
    if not report or not report.report_path or not os.path.exists(report.report_path):
        raise HTTPException(404, "报告文件不存在")
    return HTMLResponse(_render_report_html(report, with_toolbar=True))
