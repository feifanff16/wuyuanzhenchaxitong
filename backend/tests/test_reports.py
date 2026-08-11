from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.api import reports
from app.models.report import ReportRecord
from app.models.result import RecognitionResult, SortingResult
from app.models.task import Task


def _seed_task(db_session, task_id: str, *, complete: bool) -> Task:
    task = Task(
        task_id=task_id,
        task_name=f"报告测试 {task_id}",
        task_time=datetime.now(timezone.utc) if complete else None,
        data_source="test.csv" if complete else None,
        task_area="测试区",
        status="completed" if complete else "failed",
        created_by="U_ADMIN",
    )
    db_session.add(task)
    if complete:
        db_session.add_all(
            [
                SortingResult(
                    task_id=task_id,
                    run_id="RUN_REPORT",
                    pulse_index=0,
                    emitter_cluster_id="EC_001",
                ),
                RecognitionResult(
                    task_id=task_id,
                    run_id="RUN_REPORT",
                    emitter_cluster_id="EC_001",
                    emitter_type="雷达",
                    confidence=0.9,
                ),
            ]
        )
    db_session.commit()
    return task


def _generate(admin_client, task_id: str):
    return admin_client.post(
        f"/api/tasks/{task_id}/reports/generate",
        json={"template_id": "template_default", "include_figures": True, "include_tables": True},
    )


def test_complete_report_generates_downloadable_docx(admin_client, db_session):
    _seed_task(db_session, "TASK_REPORT_COMPLETE", complete=True)

    response = _generate(admin_client, "TASK_REPORT_COMPLETE")

    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["status"] == "completed"
    assert payload["issues"] == []
    report_path = Path(payload["report"]["report_path"])
    assert report_path.is_file()
    assert report_path.read_bytes().startswith(b"PK")
    download = admin_client.get(f"/api/reports/{payload['report']['report_id']}/download")
    assert download.status_code == 200
    assert download.content.startswith(b"PK")


def test_print_html_contains_docx_table_content(admin_client, db_session):
    _seed_task(db_session, "TASK_REPORT_TABLES", complete=True)
    payload = _generate(admin_client, "TASK_REPORT_TABLES").json()
    report = db_session.query(ReportRecord).filter(
        ReportRecord.report_id == payload["report"]["report_id"]
    ).one()

    html = reports._render_report_html(report, with_toolbar=False)

    assert "分析编号" in html
    assert "TASK_REPORT_TABLES" in html
    assert "分选脉冲数" in html
    assert "置信度" in html
    assert "<table" in html


def test_missing_data_generates_partial_docx_with_issues(admin_client, db_session):
    _seed_task(db_session, "TASK_REPORT_PARTIAL", complete=False)

    response = _generate(admin_client, "TASK_REPORT_PARTIAL")

    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["status"] == "partial"
    assert payload["issues"]
    assert Path(payload["report"]["report_path"]).is_file()


def test_body_failure_still_generates_partial_docx(admin_client, db_session, monkeypatch):
    _seed_task(db_session, "TASK_REPORT_FAILURE", complete=True)
    monkeypatch.setattr(reports, "_build_report_docx", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("正文失败")))

    response = _generate(admin_client, "TASK_REPORT_FAILURE")

    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["status"] == "partial"
    assert any("正文失败" in issue for issue in payload["issues"])
    assert Path(payload["report"]["report_path"]).is_file()


def test_report_template_create_update_default_download_and_delete(admin_client):
    upload = admin_client.post(
        "/api/report-templates",
        data={
            "template_name": "单位快报模板",
            "description": "初始说明",
            "content": "{{分析名称}}\n\n{{识别结果统计表}}",
        },
    )
    assert upload.status_code == 201, upload.text
    template = upload.json()
    template_id = template["template_id"]
    assert template["template_name"] == "单位快报模板"
    assert "{{分析名称}}" in template["placeholders"]

    edited = admin_client.put(
        f"/api/report-templates/{template_id}/editable",
        json={"template_name": "单位快报模板-修订", "description": "修订说明", "content": "{{分析编号}}\n\n{{综合判断结论}}"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["template_name"] == "单位快报模板-修订"
    assert "{{分析编号}}" in edited.json()["placeholders"]

    defaulted = admin_client.put(f"/api/report-templates/{template_id}/default")
    assert defaulted.status_code == 200, defaulted.text
    assert defaulted.json()["is_default"] is True

    listing = admin_client.get("/api/report-templates")
    assert listing.status_code == 200
    listed = {item["template_id"]: item for item in listing.json()["templates"]}
    assert listed[template_id]["is_default"] is True

    download = admin_client.get(f"/api/report-templates/{template_id}/download")
    assert download.status_code == 200
    assert download.content.startswith(b"PK")

    deleted = admin_client.delete(f"/api/report-templates/{template_id}")
    assert deleted.status_code == 200, deleted.text
    listing_after_delete = admin_client.get("/api/report-templates").json()["templates"]
    assert template_id not in {item["template_id"] for item in listing_after_delete}
    assert any(item["template_id"] == reports.DEFAULT_TEMPLATE_ID and item["is_default"] for item in listing_after_delete)


def test_default_template_is_editable_downloadable_and_resettable(admin_client):
    listing = admin_client.get("/api/report-templates")
    assert listing.status_code == 200
    default_template = next(item for item in listing.json()["templates"] if item["template_id"] == reports.DEFAULT_TEMPLATE_ID)
    assert default_template["system_default"] is True

    edited = admin_client.put(
        f"/api/report-templates/{reports.DEFAULT_TEMPLATE_ID}",
        data={"template_name": "默认模板（自定义）", "description": "可编辑默认模板"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["template_name"] == "默认模板（自定义）"

    download = admin_client.get(f"/api/report-templates/{reports.DEFAULT_TEMPLATE_ID}/download")
    assert download.status_code == 200
    assert download.content.startswith(b"PK")

    reset = admin_client.delete(f"/api/report-templates/{reports.DEFAULT_TEMPLATE_ID}")
    assert reset.status_code == 200, reset.text
    assert "恢复" in reset.json()["message"]


def test_generated_report_can_be_edited_before_download(admin_client, db_session):
    _seed_task(db_session, "TASK_REPORT_EDITABLE", complete=True)
    payload = _generate(admin_client, "TASK_REPORT_EDITABLE").json()
    report_id = payload["report"]["report_id"]

    editable = admin_client.get(f"/api/reports/{report_id}/editable")
    assert editable.status_code == 200, editable.text
    assert "TASK_REPORT_EDITABLE" in editable.json()["content"]

    saved = admin_client.put(
        f"/api/reports/{report_id}/editable",
        json={"content": "下载前修订标题\n\n项目 | 内容\n分析编号 | TASK_REPORT_EDITABLE"},
    )
    assert saved.status_code == 200, saved.text
    assert "edited" in saved.json()["status"]

    edited_again = admin_client.get(f"/api/reports/{report_id}/editable")
    assert edited_again.status_code == 200
    assert "下载前修订标题" in edited_again.json()["content"]

    download = admin_client.get(f"/api/reports/{report_id}/download")
    assert download.status_code == 200
    assert download.content.startswith(b"PK")





