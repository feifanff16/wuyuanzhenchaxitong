"""雷达型号库查询、审核发布和导出 API。"""

from math import ceil
from pathlib import Path
import tempfile

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import get_current_user, require_admin
from app.core.config import settings
from app.core.database import get_db
from app.models.radar_library import RadarLibraryVersion, RadarModelEntry
from app.models.user import User
from app.schemas.common import PaginatedResponse, PaginationInfo
from app.schemas.radar_library import (
    DraftCreateRequest,
    RadarLibraryVersionResponse,
    RadarModelCreate,
    RadarModelResponse,
    RadarModelUpdate,
)
from app.services.radar_library import (
    RadarLibraryConflictError,
    RadarLibraryNotFoundError,
    RadarLibraryValidationError,
    clone_current_to_draft,
    create_draft_from_csv,
    export_version_files,
    get_model,
    get_version,
    publish_version,
    require_draft,
)


router = APIRouter(prefix="/api/radar-library", tags=["雷达型号库"])


def _translate_error(exc: Exception) -> HTTPException:
    if isinstance(exc, RadarLibraryNotFoundError):
        return HTTPException(404, str(exc))
    if isinstance(exc, RadarLibraryConflictError):
        return HTTPException(409, str(exc))
    if isinstance(exc, RadarLibraryValidationError):
        return HTTPException(422, str(exc))
    return HTTPException(500, str(exc))


@router.get("/current", response_model=RadarLibraryVersionResponse)
def current_library(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    version = db.query(RadarLibraryVersion).filter(RadarLibraryVersion.status == "published").first()
    if not version:
        raise HTTPException(404, "尚未发布雷达型号库")
    return version


@router.get("/versions", response_model=list[RadarLibraryVersionResponse])
def list_versions(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    return db.query(RadarLibraryVersion).order_by(RadarLibraryVersion.version_no.desc()).all()


@router.post("/imports", response_model=RadarLibraryVersionResponse, status_code=201)
async def import_truth_file(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    suffix = Path(file.filename or "source.csv").suffix or ".csv"
    storage_root = Path(settings.STORAGE_ROOT)
    storage_root.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix, dir=storage_root) as handle:
            temp_path = Path(handle.name)
            while chunk := await file.read(1024 * 1024):
                handle.write(chunk)
        version = create_draft_from_csv(db, temp_path, admin.user_id)
        version.source_filename = file.filename or "source.csv"
        db.commit()
        db.refresh(version)
        return version
    except (RadarLibraryConflictError, RadarLibraryValidationError) as exc:
        db.rollback()
        raise _translate_error(exc)
    finally:
        if temp_path and temp_path.exists():
            temp_path.unlink()


@router.post("/drafts", response_model=RadarLibraryVersionResponse, status_code=201)
def create_draft(
    data: DraftCreateRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    try:
        return clone_current_to_draft(db, admin.user_id, data.source_version_id)
    except (RadarLibraryConflictError, RadarLibraryNotFoundError) as exc:
        raise _translate_error(exc)


@router.get("/versions/{version_id}/models", response_model=PaginatedResponse[RadarModelResponse])
def list_models(
    version_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
    keyword: str | None = None,
    platform_type: str | None = None,
    enabled: bool | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    try:
        get_version(db, version_id)
    except RadarLibraryNotFoundError as exc:
        raise _translate_error(exc)
    query = db.query(RadarModelEntry).filter(RadarModelEntry.version_id == version_id)
    if keyword:
        normalized_keyword = keyword.strip()
        term = f"%{normalized_keyword}%"
        conditions = [
            RadarModelEntry.canonical_name.ilike(term),
            RadarModelEntry.display_name.ilike(term),
        ]
        if normalized_keyword.isdigit():
            conditions.append(RadarModelEntry.radar_id == int(normalized_keyword))
        query = query.filter(or_(*conditions))
    if platform_type:
        query = query.filter(RadarModelEntry.platform_type == platform_type)
    if enabled is not None:
        query = query.filter(RadarModelEntry.is_enabled == enabled)
    total = query.count()
    items = query.order_by(RadarModelEntry.radar_id).offset((page - 1) * page_size).limit(page_size).all()
    return PaginatedResponse(
        data=[RadarModelResponse.model_validate(item) for item in items],
        pagination=PaginationInfo(page=page, page_size=page_size, total=total, total_pages=max(1, ceil(total / page_size))),
    )


@router.get("/versions/{version_id}/models/{radar_id}", response_model=RadarModelResponse)
def model_detail(version_id: str, radar_id: int, db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    try:
        return get_model(db, version_id, radar_id)
    except RadarLibraryNotFoundError as exc:
        raise _translate_error(exc)


@router.post("/versions/{version_id}/models", response_model=RadarModelResponse, status_code=201)
def add_model(
    version_id: str,
    data: RadarModelCreate,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    try:
        version = get_version(db, version_id)
        require_draft(version)
        model = RadarModelEntry(
            version_id=version_id,
            display_name=data.display_name or data.canonical_name,
            **data.model_dump(exclude={"display_name"}),
        )
        db.add(model)
        version.model_count += 1
        db.commit()
        db.refresh(model)
        return model
    except (RadarLibraryConflictError, RadarLibraryNotFoundError) as exc:
        db.rollback()
        raise _translate_error(exc)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "RadarID 或正式标签已存在")


@router.put("/versions/{version_id}/models/{radar_id}", response_model=RadarModelResponse)
def update_model(
    version_id: str,
    radar_id: int,
    data: RadarModelUpdate,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    try:
        version = get_version(db, version_id)
        require_draft(version)
        model = get_model(db, version_id, radar_id)
        for key, value in data.model_dump(exclude_unset=True).items():
            setattr(model, key, value)
        db.commit()
        db.refresh(model)
        return model
    except (RadarLibraryConflictError, RadarLibraryNotFoundError) as exc:
        db.rollback()
        raise _translate_error(exc)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "正式标签与其他型号冲突")


@router.post("/versions/{version_id}/models/{radar_id}/disable", response_model=RadarModelResponse)
def disable_model(version_id: str, radar_id: int, db: Session = Depends(get_db), _admin: User = Depends(require_admin)):
    try:
        version = get_version(db, version_id)
        require_draft(version)
        model = get_model(db, version_id, radar_id)
        model.is_enabled = False
        db.commit()
        db.refresh(model)
        return model
    except (RadarLibraryConflictError, RadarLibraryNotFoundError) as exc:
        db.rollback()
        raise _translate_error(exc)


@router.post("/versions/{version_id}/publish", response_model=RadarLibraryVersionResponse)
def publish(version_id: str, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    try:
        return publish_version(db, version_id, admin.user_id)
    except (RadarLibraryConflictError, RadarLibraryNotFoundError, RadarLibraryValidationError) as exc:
        db.rollback()
        raise _translate_error(exc)


@router.delete("/versions/{version_id}")
def discard_draft(version_id: str, db: Session = Depends(get_db), _admin: User = Depends(require_admin)):
    try:
        version = get_version(db, version_id)
        require_draft(version)
        db.delete(version)
        db.commit()
        return {"message": "草稿已放弃", "version_id": version_id}
    except (RadarLibraryConflictError, RadarLibraryNotFoundError) as exc:
        db.rollback()
        raise _translate_error(exc)


@router.get("/versions/{version_id}/export")
def export_library(
    version_id: str,
    format: str = Query(..., pattern="^(labels|summary|modes)$"),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    try:
        version = get_version(db, version_id)
        files = export_version_files(db, version)
        return FileResponse(files[format], media_type="text/csv; charset=utf-8", filename=files[format].name)
    except RadarLibraryNotFoundError as exc:
        raise _translate_error(exc)
