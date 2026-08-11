"""快报 Schema。"""

from typing import Optional
from datetime import datetime
from pydantic import BaseModel


class ReportGenerateRequest(BaseModel):
    template_id: str = "template_default"
    include_figures: bool = True
    include_tables: bool = True


class ReportTemplateItem(BaseModel):
    template_id: str
    template_name: str
    description: Optional[str] = None
    file_path: str
    placeholders: list[str] = []
    is_default: bool = False
    builtin: bool = False
    system_default: bool = False
    uploaded_at: Optional[datetime] = None
    uploaded_by: Optional[str] = None
    file_size: Optional[int] = None


class ReportResponse(BaseModel):
    report_id: str
    task_id: str
    template_id: str
    report_name: str
    report_path: str
    generated_by: Optional[str]
    generated_at: Optional[datetime]
    status: str
    file_size: Optional[int] = None

    class Config:
        from_attributes = True


class ReportSection(BaseModel):
    title: str
    items: list[str] = []


class ReportPreviewResponse(BaseModel):
    task_id: str
    can_generate: bool
    is_complete: bool
    issues: list[str] = []
    sections: list[ReportSection] = []


class ReportGenerateResponse(BaseModel):
    task_id: str
    status: str
    message: str
    issues: list[str] = []
    report: ReportResponse


class ReportListResponse(BaseModel):
    reports: list[ReportResponse]


class ReportTemplateListResponse(BaseModel):
    templates: list[ReportTemplateItem]
