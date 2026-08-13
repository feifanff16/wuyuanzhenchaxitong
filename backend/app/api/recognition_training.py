"""Recognition model training APIs."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.core.auth import get_current_user, require_admin
from app.core.config import settings
from app.core.database import get_db
from app.models.training import RecognitionModelVersion, RecognitionTrainingJob
from app.models.user import User
from app.schemas.training import (
    RecognitionModelVersionListResponse,
    RecognitionModelSaveRequest,
    RecognitionModelSaveResponse,
    RecognitionTrainingJobCreate,
    RecognitionTrainingJobResponse,
    RecognitionTrainingListResponse,
    RecognitionTrainingLogsResponse,
    RecognitionTrainingStartResponse,
    RecognitionTrainingUploadResponse,
)
from app.services.recognition_training_runner import (
    cancel_job,
    ensure_job_dirs,
    job_to_item,
    model_to_item,
    start_job_background,
    validate_current_model_background,
)
from app.utils.storage import copy_upload_limited, safe_child_path, safe_upload_name

router = APIRouter(prefix="/api/recognition-training", tags=["识别模型训练"])

DATASET_EXTENSIONS = {".csv"}


@router.post("/jobs", response_model=RecognitionTrainingJobResponse)
def create_job(
    payload: RecognitionTrainingJobCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    job = RecognitionTrainingJob(
        job_name=payload.job_name,
        algorithm_id=payload.algorithm_id,
        model_name=payload.model_name,
        params_json=json.dumps(payload.params, ensure_ascii=False),
        created_by=user.user_id,
    )
    db.add(job)
    db.flush()
    dirs = ensure_job_dirs(job.job_id)
    job.dataset_dir = str(dirs["train_dataset"])
    job.output_dir = str(dirs["output"])
    job.log_path = str(dirs["logs"] / "train.log")
    db.commit()
    db.refresh(job)
    return {"job": job_to_item(job)}


@router.get("/jobs", response_model=RecognitionTrainingListResponse)
def list_jobs(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    query = db.query(RecognitionTrainingJob)
    if user.role != "admin":
        query = query.filter(RecognitionTrainingJob.created_by == user.user_id)
    jobs = query.order_by(RecognitionTrainingJob.created_at.desc()).limit(100).all()
    return {"jobs": [job_to_item(job) for job in jobs]}


@router.get("/jobs/{job_id}", response_model=RecognitionTrainingJobResponse)
def get_job(
    job_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    job = _get_owned_job(db, user, job_id)
    return {"job": job_to_item(job)}


@router.post("/jobs/{job_id}/upload-dataset", response_model=RecognitionTrainingUploadResponse)
def upload_dataset(
    job_id: str,
    dataset_type: str = Form("train"),
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    job = _get_owned_job(db, user, job_id)
    if job.status in {"running", "success"}:
        raise HTTPException(409, "当前任务状态不允许上传训练数据")
    if dataset_type not in {"train", "test"}:
        raise HTTPException(400, "dataset_type 只能是 train 或 test")
    dirs = ensure_job_dirs(job.job_id)
    dataset_dir = dirs["test_dataset"] if dataset_type == "test" else dirs["train_dataset"]
    uploaded: list[str] = []
    for upload in files:
        safe_name = safe_upload_name(upload.filename or "", DATASET_EXTENSIONS)
        target = safe_child_path(dataset_dir, safe_name)
        copy_upload_limited(upload.file, target, settings.MAX_FILE_SIZE_BYTES)
        _normalize_zhongshan_training_csv(target, keep_extra_columns=dataset_type == "test")
        if dataset_type == "train":
            _split_training_csv_by_radar_id(target)
        uploaded.append(safe_name)
    if dataset_type == "train":
        job.status = "data_uploaded"
    db.commit()
    db.refresh(job)
    return {
        "job_id": job.job_id,
        "dataset_type": dataset_type,
        "uploaded_files": uploaded,
        "dataset_file_count": len([item for item in dataset_dir.iterdir() if item.is_file()]),
    }


@router.post("/jobs/{job_id}/start", response_model=RecognitionTrainingStartResponse)
def start_job(
    job_id: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    job = _get_owned_job(db, user, job_id)
    if job.status == "running":
        raise HTTPException(409, "训练任务正在运行")
    dirs = ensure_job_dirs(job.job_id)
    if not any(dirs["train_dataset"].glob("*")):
        raise HTTPException(400, "请先上传训练数据")
    job.status = "queued"
    job.progress = 1
    job.error_message = None
    db.commit()
    background_tasks.add_task(start_job_background, job.job_id)
    return {"job_id": job.job_id, "status": job.status, "message": "训练任务已提交"}


@router.post("/jobs/{job_id}/validate-current", response_model=RecognitionTrainingStartResponse)
def validate_current_model(
    job_id: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    job = _get_owned_job(db, user, job_id)
    if job.status == "running":
        raise HTTPException(409, "验证任务正在运行")
    dirs = ensure_job_dirs(job.job_id)
    if not any(dirs["test_dataset"].glob("*")):
        raise HTTPException(400, "请先上传测试集")
    job.status = "queued"
    job.progress = 1
    job.error_message = None
    db.commit()
    background_tasks.add_task(validate_current_model_background, job.job_id)
    return {"job_id": job.job_id, "status": job.status, "message": "当前模型验证任务已提交"}


@router.post("/jobs/{job_id}/cancel", response_model=RecognitionTrainingStartResponse)
def cancel_training_job(
    job_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    job = _get_owned_job(db, user, job_id)
    stopped = cancel_job(job.job_id)
    job.status = "cancelled"
    job.progress = 100
    db.commit()
    return {
        "job_id": job.job_id,
        "status": job.status,
        "message": "训练进程已取消" if stopped else "训练任务已标记为取消",
    }


@router.get("/jobs/{job_id}/logs", response_model=RecognitionTrainingLogsResponse)
def get_logs(
    job_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    job = _get_owned_job(db, user, job_id)
    if not job.log_path:
        return {"job_id": job.job_id, "log": ""}
    path = Path(job.log_path)
    if not path.exists():
        return {"job_id": job.job_id, "log": ""}
    return {"job_id": job.job_id, "log": path.read_text(encoding="utf-8", errors="replace")[-20000:]}


@router.get("/models", response_model=RecognitionModelVersionListResponse)
def list_models(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    query = db.query(RecognitionModelVersion)
    if user.role != "admin":
        query = query.filter(RecognitionModelVersion.created_by == user.user_id)
    models = query.order_by(RecognitionModelVersion.created_at.desc()).limit(100).all()
    return {"models": [model_to_item(model) for model in models]}


@router.post("/models/{model_id}/activate", response_model=RecognitionModelVersionListResponse)
def activate_model(
    model_id: str,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    model = db.query(RecognitionModelVersion).filter_by(model_id=model_id).first()
    if not model:
        raise HTTPException(404, "模型版本不存在")
    db.query(RecognitionModelVersion).filter(
        RecognitionModelVersion.algorithm_id == model.algorithm_id
    ).update({"is_active": False})
    model.is_active = True
    db.commit()
    models = db.query(RecognitionModelVersion).order_by(RecognitionModelVersion.created_at.desc()).limit(100).all()
    return {"models": [model_to_item(item) for item in models]}


@router.post("/models/{model_id}/save", response_model=RecognitionModelSaveResponse)
def save_model_as_algorithm(
    model_id: str,
    payload: RecognitionModelSaveRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    model = db.query(RecognitionModelVersion).filter_by(model_id=model_id).first()
    if not model:
        raise HTTPException(404, "模型版本不存在")
    if user.role != "admin" and model.created_by != user.user_id:
        raise HTTPException(403, "无权保存该模型版本")

    if payload.mode == "clone_algorithm":
        saved_model, algorithm_id = _clone_model_as_algorithm(db, model, payload, user)
        message = "模型已另存为新识别算法"
    else:
        saved_model, algorithm_id = _overwrite_algorithm_model(db, model, user)
        message = "模型已覆盖当前识别算法"

    from app.api.admin import _sync_algorithms_from_manifests
    from app.api.algorithms import _invalidate_algo_cache

    _sync_algorithms_from_manifests(db)
    _invalidate_algo_cache()
    db.commit()
    db.refresh(saved_model)
    return {"message": message, "model": model_to_item(saved_model), "algorithm_id": algorithm_id}


def _get_owned_job(db: Session, user: User, job_id: str) -> RecognitionTrainingJob:
    job = db.query(RecognitionTrainingJob).filter_by(job_id=job_id).first()
    if not job:
        raise HTTPException(404, "训练任务不存在")
    if user.role != "admin" and job.created_by != user.user_id:
        raise HTTPException(403, "无权访问该训练任务")
    return job


def _normalize_zhongshan_training_csv(path: Path, keep_extra_columns: bool = False) -> None:
    """Rewrite uploaded CSV into the numeric format expected by train.py.

    The Zhongshan training script uses numpy.loadtxt and expects exactly:
    RadarID, TOA, DOA, CF(GHz), PW(us), PA. Platform-exported CSV files may
    include extra text columns such as "dakd ID"; those must be dropped before
    training.
    """
    if path.suffix.lower() != ".csv":
        return
    try:
        import pandas as pd
    except Exception as exc:
        raise HTTPException(500, "缺少 pandas，无法预处理训练数据") from exc

    try:
        frame = pd.read_csv(path, encoding="utf-8-sig")
    except UnicodeDecodeError:
        frame = pd.read_csv(path, encoding="gbk")

    aliases = {
        "RadarID": ["RadarID", "radar_id", "target_id", "label"],
        "TOA": ["TOA", "toa", "toa_s", "toa_us", "到达时间"],
        "DOA": ["DOA", "doa", "doa_deg", "azimuth", "方位"],
        "CF": ["CF", "cf", "rf", "rf_MHz", "freq", "frequency", "载频"],
        "PW": ["PW", "pw", "pw_us", "pulse_width", "脉宽"],
        "PA": ["PA", "pa", "pa_dBm", "amp", "amplitude", "幅度"],
    }
    selected: dict[str, str] = {}
    normalized_names = {str(column).strip().lower(): str(column) for column in frame.columns}
    for target_name, candidates in aliases.items():
        for candidate in candidates:
            source = normalized_names.get(candidate.lower())
            if source:
                selected[target_name] = source
                break
    missing = [name for name in aliases if name not in selected]
    if missing:
        raise HTTPException(400, f"训练数据缺少必要列: {', '.join(missing)}")

    standard_columns = ["RadarID", "TOA", "DOA", "CF", "PW", "PA"]
    output = frame[[selected[name] for name in standard_columns]].copy()
    output.columns = standard_columns
    for column in standard_columns:
        output[column] = pd.to_numeric(output[column], errors="coerce")
    output = output.dropna(subset=standard_columns)
    if output.empty:
        raise HTTPException(400, "训练数据没有可用的数值行")

    # The training script expects CF in GHz. Platform CSVs often store MHz.
    cf_median = float(output["CF"].abs().median())
    if cf_median > 1000:
        output["CF"] = output["CF"] / 1000.0

    if keep_extra_columns:
        selected_sources = set(selected.values())
        for column in frame.columns:
            if column in selected_sources or column in output.columns:
                continue
            output[column] = frame.loc[output.index, column]

    output.to_csv(path, index=False, encoding="utf-8")


def _split_training_csv_by_radar_id(path: Path) -> None:
    """Create PDW_receiver_{RadarID}.csv files required by train.py."""
    if path.suffix.lower() != ".csv":
        return
    try:
        import pandas as pd
    except Exception as exc:
        raise HTTPException(500, "缺少 pandas，无法拆分训练数据") from exc

    frame = pd.read_csv(path, encoding="utf-8-sig")
    required = ["RadarID", "TOA", "DOA", "CF", "PW", "PA"]
    missing = [column for column in required if column not in frame.columns]
    if missing:
        raise HTTPException(400, f"训练数据缺少必要列: {', '.join(missing)}")
    frame = frame[required].copy()
    for column in required:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.dropna(subset=required)
    if frame.empty:
        raise HTTPException(400, "训练数据没有可用的数值行")

    for radar_id, group in frame.groupby(frame["RadarID"].astype(int), sort=True):
        if int(radar_id) <= 0:
            continue
        output = path.parent / f"PDW_receiver_{int(radar_id)}.csv"
        group.to_csv(output, index=False, encoding="utf-8")


def _algorithms_dir() -> Path:
    return Path(settings.ALGORITHM_ROOT).resolve()


def _registry_path() -> Path:
    return _algorithms_dir() / "algorithm_registry.json"


def _load_registry() -> dict:
    path = _registry_path()
    if not path.exists():
        return {"params": {}}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"params": {}}


def _save_registry(config: dict) -> None:
    _registry_path().write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")


def _safe_algorithm_id(value: str) -> str:
    text = re.sub(r"[^a-zA-Z0-9_]+", "_", value.strip()).strip("_").lower()
    if not text:
        raise HTTPException(400, "算法ID不能为空")
    if len(text) > 64:
        raise HTTPException(400, "算法ID不能超过64个字符")
    return text


def _source_algorithm_dir(algorithm_id: str) -> Path:
    for manifest_path in _algorithms_dir().glob("*/manifest.json"):
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if manifest.get("algorithm_id") == algorithm_id:
            return manifest_path.parent
    raise HTTPException(404, f"算法 {algorithm_id} 不存在")


def _copy_algorithm_tree(source: Path, target: Path) -> None:
    shutil.copytree(
        source,
        target,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"),
    )


def _relative_to_algorithm(path: Path, algorithm_dir: Path) -> str:
    try:
        return str(path.resolve().relative_to(algorithm_dir.resolve())).replace("\\", "/")
    except ValueError:
        return str(path.resolve())


def _job_for_model(db: Session, model: RecognitionModelVersion) -> RecognitionTrainingJob:
    job = db.query(RecognitionTrainingJob).filter_by(job_id=model.job_id).first()
    if not job:
        raise HTTPException(404, "模型关联的训练任务不存在")
    return job


def _copy_model_assets(
    model: RecognitionModelVersion,
    target_dir: Path,
    job: RecognitionTrainingJob,
) -> tuple[Path, Path]:
    source_model = Path(model.model_path)
    if not source_model.exists():
        raise HTTPException(404, "模型文件不存在")
    model_dir = target_dir / "trained_models"
    data_dir = target_dir / "trained_data" / model.model_id
    model_dir.mkdir(parents=True, exist_ok=True)
    data_dir.parent.mkdir(parents=True, exist_ok=True)

    target_model = model_dir / f"{model.model_id}.pt"
    shutil.copy2(source_model, target_model)

    source_train_dir = Path(job.dataset_dir or "")
    if source_train_dir.exists():
        if data_dir.exists():
            shutil.rmtree(data_dir)
        shutil.copytree(source_train_dir, data_dir, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    else:
        data_dir.mkdir(parents=True, exist_ok=True)
    return target_model, data_dir


def _params_for_saved_model(algorithm_dir: Path, model_path: Path, train_data_dir: Path) -> dict:
    return {
        "model_path": _relative_to_algorithm(model_path, algorithm_dir),
        "train_data_dir": _relative_to_algorithm(train_data_dir, algorithm_dir),
        "seq_len": 512,
        "device": "auto",
        "torch_num_threads": 1,
        "confidence": 0.85,
    }


def _clone_model_as_algorithm(
    db: Session,
    model: RecognitionModelVersion,
    payload: RecognitionModelSaveRequest,
    user: User,
) -> tuple[RecognitionModelVersion, str]:
    source_dir = _source_algorithm_dir(model.algorithm_id)
    raw_algorithm_id = payload.algorithm_id or f"{model.algorithm_id}_{model.version}"
    algorithm_id = _safe_algorithm_id(raw_algorithm_id)
    target_dir = _algorithms_dir() / algorithm_id
    if target_dir.exists():
        raise HTTPException(409, "目标算法ID已存在")

    _copy_algorithm_tree(source_dir, target_dir)
    job = _job_for_model(db, model)
    target_model, train_data_dir = _copy_model_assets(model, target_dir, job)
    params = _params_for_saved_model(target_dir, target_model, train_data_dir)

    manifest_path = target_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["algorithm_id"] = algorithm_id
    manifest["algorithm_name"] = payload.algorithm_name or f"{model.model_name}（训练模型）"
    manifest["version"] = model.version
    manifest["enabled"] = True
    manifest["params"] = params
    manifest["runtime_assets"] = [
        params["model_path"],
        {"path": params["train_data_dir"], "runtime_required": True},
    ]
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    config = _load_registry()
    config.setdefault("params", {})[algorithm_id] = dict(params)
    _save_registry(config)

    saved = RecognitionModelVersion(
        job_id=model.job_id,
        algorithm_id=algorithm_id,
        model_name=model.model_name,
        version=model.version,
        model_path=str(target_model),
        metrics_json=model.metrics_json,
        is_active=True,
        created_by=user.user_id,
    )
    db.add(saved)
    return saved, algorithm_id


def _overwrite_algorithm_model(
    db: Session,
    model: RecognitionModelVersion,
    user: User,
) -> tuple[RecognitionModelVersion, str]:
    algorithm_id = model.algorithm_id
    target_dir = _source_algorithm_dir(algorithm_id)
    job = _job_for_model(db, model)
    target_model, train_data_dir = _copy_model_assets(model, target_dir, job)
    params = _params_for_saved_model(target_dir, target_model, train_data_dir)

    config = _load_registry()
    config.setdefault("params", {})[algorithm_id] = {
        **(config.get("params", {}).get(algorithm_id, {}) or {}),
        **params,
    }
    _save_registry(config)

    db.query(RecognitionModelVersion).filter(
        RecognitionModelVersion.algorithm_id == algorithm_id
    ).update({"is_active": False})
    saved = RecognitionModelVersion(
        job_id=model.job_id,
        algorithm_id=algorithm_id,
        model_name=model.model_name,
        version=model.version,
        model_path=str(target_model),
        metrics_json=model.metrics_json,
        is_active=True,
        created_by=user.user_id,
    )
    db.add(saved)
    return saved, algorithm_id
