"""Local recognition training runner."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.training import RecognitionModelVersion, RecognitionTrainingJob
from app.utils.storage import _validate_path_id

RUNNING_PROCESSES: dict[str, subprocess.Popen] = {}
RUNNING_LOCK = Lock()


def recognition_training_root() -> Path:
    root = Path(settings.STORAGE_ROOT) / "recognition_training"
    root.mkdir(parents=True, exist_ok=True)
    return root


def ensure_job_dirs(job_id: str) -> dict[str, Path]:
    _validate_path_id(job_id, label="job_id")
    base = (recognition_training_root() / job_id).resolve()
    root = recognition_training_root().resolve()
    base.relative_to(root)
    dirs = {
        "base": base,
        "dataset": base / "dataset",
        "train_dataset": base / "train_dataset",
        "test_dataset": base / "test_dataset",
        "logs": base / "logs",
        "output": base / "output",
    }
    for path in dirs.values():
        path.mkdir(parents=True, exist_ok=True)
    return dirs


def dataset_file_count(job: RecognitionTrainingJob) -> int:
    if not job.dataset_dir:
        return 0
    path = Path(job.dataset_dir)
    if not path.exists():
        return 0
    return sum(1 for item in path.iterdir() if item.is_file())


def typed_dataset_file_count(job: RecognitionTrainingJob, dataset_type: str) -> int:
    dirs = ensure_job_dirs(job.job_id)
    key = "test_dataset" if dataset_type == "test" else "train_dataset"
    path = dirs[key]
    return sum(1 for item in path.iterdir() if item.is_file())


def job_to_item(job: RecognitionTrainingJob) -> dict[str, Any]:
    params = _loads(job.params_json, {})
    metrics = _loads(job.metrics_json, None)
    return {
        "job_id": job.job_id,
        "job_name": job.job_name,
        "algorithm_id": job.algorithm_id,
        "model_name": job.model_name,
        "status": job.status,
        "params": params,
        "metrics": metrics,
        "progress": job.progress or 0,
        "error_message": job.error_message,
        "dataset_file_count": dataset_file_count(job),
        "train_file_count": typed_dataset_file_count(job, "train"),
        "test_file_count": typed_dataset_file_count(job, "test"),
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
    }


def model_to_item(model: RecognitionModelVersion) -> dict[str, Any]:
    return {
        "model_id": model.model_id,
        "job_id": model.job_id,
        "algorithm_id": model.algorithm_id,
        "model_name": model.model_name,
        "version": model.version,
        "model_path": model.model_path,
        "metrics": _loads(model.metrics_json, None),
        "is_active": bool(model.is_active),
        "created_at": model.created_at,
    }


def start_job_background(job_id: str) -> None:
    run_training_job(job_id)


def validate_current_model_background(job_id: str) -> None:
    run_current_model_validation_job(job_id)


def cancel_job(job_id: str) -> bool:
    with RUNNING_LOCK:
        proc = RUNNING_PROCESSES.get(job_id)
    if proc and proc.poll() is None:
        proc.terminate()
        return True
    return False


def run_training_job(job_id: str) -> None:
    db = SessionLocal()
    try:
        job = db.query(RecognitionTrainingJob).filter_by(job_id=job_id).first()
        if not job:
            return
        dirs = ensure_job_dirs(job.job_id)
        log_path = dirs["logs"] / "train.log"
        output_model = dirs["output"] / "model.pt"
        config_path = dirs["base"] / "training_config.json"
        params = _loads(job.params_json, {})
        config = {
            "job_id": job.job_id,
            "algorithm_id": job.algorithm_id,
            "model_name": job.model_name,
            "dataset_dir": str(dirs["train_dataset"]),
            "test_dataset_dir": str(dirs["test_dataset"]),
            "output_model": str(output_model),
            "params": params,
        }
        config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")

        job.status = "running"
        job.started_at = datetime.now(timezone.utc)
        job.progress = 10
        job.log_path = str(log_path)
        job.output_dir = str(dirs["output"])
        db.commit()

        if job.algorithm_id != "zhongshan_recognition_v1":
            raise RuntimeError(f"算法 {job.algorithm_id} 暂未接入本机训练器")
        if typed_dataset_file_count(job, "train") <= 0:
            raise RuntimeError("请先上传训练数据")

        command = _build_zhongshan_command(dirs["train_dataset"], output_model, params)
        _append_log(log_path, "启动训练命令: " + " ".join(command))
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        process = subprocess.Popen(
            command,
            cwd=str(Path(settings.ALGORITHM_ROOT) / "zhongshan_identify"),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        with RUNNING_LOCK:
            RUNNING_PROCESSES[job_id] = process
        assert process.stdout is not None
        total_epochs = int(params.get("epochs", 50))
        for line in process.stdout:
            text = line.rstrip()
            _append_log(log_path, text)
            _update_training_progress_from_log(db, job_id, text, total_epochs)
        return_code = process.wait()
        with RUNNING_LOCK:
            RUNNING_PROCESSES.pop(job_id, None)
        if return_code != 0:
            current_job = _refresh_job(db, job_id)
            if current_job and current_job.status == "cancelled":
                _append_log(log_path, "训练已取消")
                return
            raise RuntimeError(f"训练进程退出码 {return_code}")
        if not output_model.exists():
            raise RuntimeError("训练完成但未生成模型文件")

        metrics = {
            "model_file_size": output_model.stat().st_size,
            "train_file_count": typed_dataset_file_count(job, "train"),
            "test_file_count": typed_dataset_file_count(job, "test"),
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }
        metrics["evaluation"] = _evaluate_against_current_model(job, output_model, params)
        job = _refresh_job(db, job_id)
        job.status = "success"
        job.progress = 100
        job.metrics_json = json.dumps(metrics, ensure_ascii=False)
        job.finished_at = datetime.now(timezone.utc)
        version = datetime.now().strftime("%Y%m%d_%H%M%S")
        db.add(RecognitionModelVersion(
            job_id=job.job_id,
            algorithm_id=job.algorithm_id,
            model_name=job.model_name,
            version=version,
            model_path=str(output_model),
            metrics_json=job.metrics_json,
            created_by=job.created_by,
        ))
        db.commit()
        _append_log(log_path, f"训练完成，模型已保存: {output_model}")
    except Exception as exc:
        job = _refresh_job(db, job_id)
        if job:
            job.status = "failed"
            job.progress = 100
            job.error_message = str(exc)
            job.finished_at = datetime.now(timezone.utc)
            db.commit()
            if job.log_path:
                _append_log(Path(job.log_path), f"训练失败: {exc}")
    finally:
        with RUNNING_LOCK:
            RUNNING_PROCESSES.pop(job_id, None)
        db.close()


def run_current_model_validation_job(job_id: str) -> None:
    db = SessionLocal()
    try:
        job = db.query(RecognitionTrainingJob).filter_by(job_id=job_id).first()
        if not job:
            return
        dirs = ensure_job_dirs(job.job_id)
        log_path = dirs["logs"] / "train.log"
        params = _loads(job.params_json, {})

        job.status = "running"
        job.started_at = datetime.now(timezone.utc)
        job.progress = 10
        job.log_path = str(log_path)
        job.output_dir = str(dirs["output"])
        db.commit()

        if job.algorithm_id != "zhongshan_recognition_v1":
            raise RuntimeError(f"算法 {job.algorithm_id} 暂未接入当前模型验证")
        if typed_dataset_file_count(job, "test") <= 0:
            raise RuntimeError("请先上传测试集")

        _append_log(log_path, "启动当前模型验证")
        evaluation = _evaluate_current_model_only(job, params)
        metrics = {
            "test_file_count": typed_dataset_file_count(job, "test"),
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "evaluation": evaluation,
        }
        job = _refresh_job(db, job_id)
        job.status = "success"
        job.progress = 100
        job.metrics_json = json.dumps(metrics, ensure_ascii=False)
        job.finished_at = datetime.now(timezone.utc)
        db.commit()
        _append_log(log_path, "当前模型验证完成")
    except Exception as exc:
        job = _refresh_job(db, job_id)
        if job:
            job.status = "failed"
            job.progress = 100
            job.error_message = str(exc)
            job.finished_at = datetime.now(timezone.utc)
            db.commit()
            if job.log_path:
                _append_log(Path(job.log_path), f"当前模型验证失败: {exc}")
    finally:
        db.close()


def _build_zhongshan_command(dataset_dir: Path, output_model: Path, params: dict[str, Any]) -> list[str]:
    command = [
        sys.executable,
        "train.py",
        "--data-dir",
        str(dataset_dir),
        "--save",
        str(output_model),
        "--epochs",
        str(int(params.get("epochs", 50))),
        "--batch",
        str(int(params.get("batch_size", params.get("batch", 32)))),
        "--lr",
        str(float(params.get("learning_rate", params.get("lr", 0.001)))),
        "--seq-len",
        str(int(params.get("seq_len", 512))),
    ]
    if str(params.get("device", "cpu")).lower() == "cpu" or params.get("cpu") is True:
        command.append("--cpu")
    return command


def _current_model_params(algorithm_id: str) -> dict[str, Any]:
    current_params = _registry_params(algorithm_id)
    if not current_params:
        current_params = {"model_path": "rbirnn_model.pt", "train_data_dir": "train_data", "seq_len": 512, "device": "cpu"}
    current_params["device"] = "cpu"
    current_params.setdefault("torch_num_threads", 1)
    current_params.setdefault("_radar_library_labels_csv", str(Path(settings.STORAGE_ROOT) / "radar_library" / "versions" / "v1" / "radar_model_labels.csv"))
    return current_params


def _evaluate_current_model_only(
    job: RecognitionTrainingJob,
    params: dict[str, Any],
) -> dict[str, Any]:
    if job.algorithm_id != "zhongshan_recognition_v1":
        return {"status": "unsupported", "message": "当前只支持中山识别模型验证"}
    dirs = ensure_job_dirs(job.job_id)
    test_files = sorted(path for path in dirs["test_dataset"].glob("*.csv") if path.is_file())
    if not test_files:
        return {"status": "skipped", "message": "未上传测试集，无法验证当前模型效果"}

    plugin_dir = Path(settings.ALGORITHM_ROOT) / "zhongshan_identify"
    current_params = _current_model_params(job.algorithm_id)
    current_params["seq_len"] = int(params.get("seq_len", current_params.get("seq_len", 512)))
    current = _evaluate_model_on_files(plugin_dir, test_files, dirs["output"] / "evaluation" / "current_model", current_params)
    return {
        "status": "success",
        "message": "已使用测试集完成当前模型验证。",
        "current_model": current,
        "trained_model": None,
        "delta_accuracy": None,
    }


def _evaluate_against_current_model(
    job: RecognitionTrainingJob,
    trained_model: Path,
    training_params: dict[str, Any],
) -> dict[str, Any]:
    if job.algorithm_id != "zhongshan_recognition_v1":
        return {"status": "unsupported", "message": "当前只支持中山识别模型效果对比"}
    dirs = ensure_job_dirs(job.job_id)
    test_files = sorted(path for path in dirs["test_dataset"].glob("*.csv") if path.is_file())
    if not test_files:
        return {"status": "skipped", "message": "未上传测试集，无法对比已有模型效果"}

    plugin_dir = Path(settings.ALGORITHM_ROOT) / "zhongshan_identify"
    current_params = _current_model_params(job.algorithm_id)

    trained_params = dict(current_params)
    trained_params.update({
        "model_path": str(trained_model),
        "train_data_dir": str(dirs["train_dataset"]),
        "seq_len": int(training_params.get("seq_len", current_params.get("seq_len", 512))),
        "device": "cpu",
    })

    current = _evaluate_model_on_files(plugin_dir, test_files, dirs["output"] / "evaluation" / "current_model", current_params)
    trained = _evaluate_model_on_files(plugin_dir, test_files, dirs["output"] / "evaluation" / "trained_model", trained_params)
    return {
        "status": "success",
        "message": "已使用同一测试集完成当前模型与新训练模型对比。",
        "current_model": current,
        "trained_model": trained,
        "delta_accuracy": _delta(trained.get("accuracy"), current.get("accuracy")),
    }


def _evaluate_model_on_files(
    plugin_dir: Path,
    test_files: list[Path],
    output_dir: Path,
    params: dict[str, Any],
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    per_file: list[dict[str, Any]] = []
    total_correct = 0
    total_pulses = 0
    confidences: list[float] = []
    total_emitters = 0
    correct_emitters = 0

    for test_file in test_files:
        run_dir = output_dir / test_file.stem
        run_dir.mkdir(parents=True, exist_ok=True)
        result = _run_recognition_adapter(plugin_dir, test_file, run_dir, params)
        metrics_path = Path(result.get("metrics_file") or run_dir / "metrics.json")
        metrics = _loads(metrics_path.read_text(encoding="utf-8") if metrics_path.exists() else None, {})
        total_correct += int(metrics.get("correct_pulses") or 0)
        total_pulses += int(metrics.get("total_pulses") or 0)
        total_emitters += int(metrics.get("total_emitters") or 0)
        correct_emitters += int(metrics.get("correct_emitters") or 0)
        if metrics.get("mean_confidence") is not None:
            confidences.append(float(metrics.get("mean_confidence") or 0))
        per_file.append({
            "file": test_file.name,
            "accuracy": metrics.get("recognition_accuracy"),
            "cluster_accuracy": metrics.get("cluster_recognition_accuracy"),
            "mean_confidence": metrics.get("mean_confidence"),
            "correct_pulses": metrics.get("correct_pulses"),
            "total_pulses": metrics.get("total_pulses"),
            "correct_emitters": metrics.get("correct_emitters"),
            "total_emitters": metrics.get("total_emitters"),
        })

    accuracy = float(total_correct / total_pulses) if total_pulses else None
    emitter_accuracy = float(correct_emitters / total_emitters) if total_emitters else None
    return {
        "accuracy": accuracy,
        "emitter_accuracy": emitter_accuracy,
        "mean_confidence": sum(confidences) / len(confidences) if confidences else None,
        "correct_pulses": total_correct,
        "total_pulses": total_pulses,
        "correct_emitters": correct_emitters,
        "total_emitters": total_emitters,
        "files": per_file,
    }


def _run_recognition_adapter(plugin_dir: Path, input_file: Path, output_dir: Path, params: dict[str, Any]) -> dict[str, Any]:
    config = {
        "input_file": str(input_file),
        "output_dir": str(output_dir),
        "params": params,
        "algorithm": {"algorithm_id": "zhongshan_recognition_v1"},
    }
    process = subprocess.run(
        [sys.executable, "main.py"],
        cwd=str(plugin_dir),
        input=json.dumps(config, ensure_ascii=False),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=int(settings.LAB_ALGORITHM_TIMEOUT_SECONDS),
    )
    (output_dir / "adapter.log").write_text((process.stdout or "") + "\n" + (process.stderr or ""), encoding="utf-8")
    if process.returncode != 0:
        raise RuntimeError(f"测试集评估失败: {process.stderr or process.stdout}")
    lines = [line for line in (process.stdout or "").splitlines() if line.strip()]
    return json.loads(lines[-1]) if lines else {}


def _registry_params(algorithm_id: str) -> dict[str, Any]:
    registry_path = Path(settings.ALGORITHM_ROOT) / "algorithm_registry.json"
    if not registry_path.exists():
        return {}
    try:
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    params = registry.get("params", {}).get(algorithm_id, {})
    return dict(params) if isinstance(params, dict) else {}


def _delta(new_value: Any, old_value: Any) -> float | None:
    try:
        if new_value is None or old_value is None:
            return None
        return float(new_value) - float(old_value)
    except Exception:
        return None


def _loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _update_training_progress_from_log(
    db: Session,
    job_id: str,
    line: str,
    total_epochs: int,
) -> None:
    match = re.search(r"Epoch\s+(\d+)\s*/\s*(\d+)", line)
    if not match:
        return
    current = int(match.group(1))
    total = int(match.group(2) or total_epochs or 1)
    if total <= 0:
        return
    progress = min(90, max(10, 10 + int((current / total) * 80)))
    job = _refresh_job(db, job_id)
    if not job or job.status != "running":
        return
    if int(job.progress or 0) >= progress:
        return
    job.progress = progress
    db.commit()


def _refresh_job(db: Session, job_id: str) -> RecognitionTrainingJob | None:
    db.expire_all()
    return db.query(RecognitionTrainingJob).filter_by(job_id=job_id).first()


def _append_log(path: Path, line: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as target:
        target.write(line + "\n")
