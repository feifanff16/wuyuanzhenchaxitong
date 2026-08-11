"""数据导入 API。"""

import csv
import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.config import settings
from app.core.auth import get_current_user, require_task_owner
from app.models.user import User
from app.models.task import Task
from app.models.data_file import DataFile
from app.schemas.data_file import (
    UploadInitRequest, UploadInitResponse, ChunkResponse, UploadCompleteResponse,
    FieldMappingUpdate, DataPreviewResponse, DataStatisticsResponse,
    ChartDataResponse, DataFilterResponse, DataFilterClearResponse,
    DataFieldMappingResponse, QuickImportSampleResponse,
)
from app.utils.digests import MD5
from app.services.chart_navigation import select_chart_rows
from app.utils.id_gen import generate_upload_id
from app.utils.storage import ensure_task_dirs, get_task_dir

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/tasks/{task_id}", tags=["数据"])

SUPPORTED_EXTENSIONS = {".csv", ".xlsx", ".xls"}
STANDARD_FIELDS = [
    "pulse_index", "toa_s", "rf_MHz", "pw_us",
    "pa_dBm", "doa_deg", "amplitude", "emitter_id", "dzkd_id",
]
REQUIRED_FIELDS = {"toa_s", "rf_MHz", "pw_us", "pa_dBm", "doa_deg"}
FIELD_ALIASES = {
    "pulseindex": "pulse_index",
    "pulseidx": "pulse_index",
    "pulseid": "pulse_index",
    "pulsenumber": "pulse_index",
    "pulsenum": "pulse_index",
    "index": "pulse_index",
    "no": "pulse_index",
    "idx": "pulse_index",
    "序号": "pulse_index",
    "toa": "toa_s",
    "timeofarrival": "toa_s",
    "arrivaltime": "toa_s",
    "timestamp": "toa_s",
    "time": "toa_s",
    "toas": "toa_s",
    "toans": "toa_s",
    "toams": "toa_s",
    "toaus": "toa_s",
    "toausec": "toa_s",
    "toausmicro": "toa_s",
    "到达时间": "toa_s",
    "到达时间秒": "toa_s",
    "到达时间纳秒": "toa_s",
    "到达时间毫秒": "toa_s",
    "到达时间微秒": "toa_s",
    "时标": "toa_s",
    "时间": "toa_s",
    "rf": "rf_MHz",
    "freq": "rf_MHz",
    "fc": "rf_MHz",
    "cf": "rf_MHz",
    "carrier": "rf_MHz",
    "carrierfrequency": "rf_MHz",
    "centerfrequency": "rf_MHz",
    "rfhz": "rf_MHz",
    "rfkhz": "rf_MHz",
    "rfmhz": "rf_MHz",
    "rfghz": "rf_MHz",
    "frequency": "rf_MHz",
    "frequencyhz": "rf_MHz",
    "frequencykhz": "rf_MHz",
    "frequencymhz": "rf_MHz",
    "frequencyghz": "rf_MHz",
    "centerfreq": "rf_MHz",
    "centerfrequency": "rf_MHz",
    "载频": "rf_MHz",
    "载频hz": "rf_MHz",
    "载频khz": "rf_MHz",
    "载频mhz": "rf_MHz",
    "载频ghz": "rf_MHz",
    "频率": "rf_MHz",
    "中心频率": "rf_MHz",
    "pw": "pw_us",
    "pulsewidth": "pw_us",
    "pulsewidthseconds": "pw_us",
    "width": "pw_us",
    "duration": "pw_us",
    "pws": "pw_us",
    "pwns": "pw_us",
    "pwms": "pw_us",
    "pwus": "pw_us",
    "pulsewidths": "pw_us",
    "pulsewidthns": "pw_us",
    "pulsewidthms": "pw_us",
    "pulsewidthus": "pw_us",
    "pwwidth": "pw_us",
    "脉宽": "pw_us",
    "脉宽秒": "pw_us",
    "脉宽纳秒": "pw_us",
    "脉宽毫秒": "pw_us",
    "脉宽微秒": "pw_us",
    "pa": "pa_dBm",
    "amp": "pa_dBm",
    "ampl": "pa_dBm",
    "power": "pa_dBm",
    "powerdbm": "pa_dBm",
    "powerdb": "pa_dBm",
    "signalpower": "pa_dBm",
    "ampdbm": "pa_dBm",
    "amplitude_dbm": "pa_dBm",
    "padbm": "pa_dBm",
    "amplitudedbm": "pa_dBm",
    "amplitudevalue": "pa_dBm",
    "功率": "pa_dBm",
    "doa": "doa_deg",
    "doadeg": "doa_deg",
    "doarad": "doa_deg",
    "aoa": "doa_deg",
    "aoadeg": "doa_deg",
    "aoarad": "doa_deg",
    "azimuth": "doa_deg",
    "azimuthdeg": "doa_deg",
    "azimuthrad": "doa_deg",
    "bearing": "doa_deg",
    "bearingdeg": "doa_deg",
    "angle": "doa_deg",
    "angledeg": "doa_deg",
    "angledegree": "doa_deg",
    "方位角": "doa_deg",
    "amplitude": "amplitude",
    "幅度": "amplitude",
    "emitterid": "emitter_id",
    "radarid": "emitter_id",
    "emitter": "emitter_id",
    "辐射源": "emitter_id",
    "dzkdid": "dzkd_id",
    "dzkdglid": "dzkd_id",
    "dzkdgl": "dzkd_id",
    "型号": "dzkd_id",
}


def _upload_dir(task_id: str, upload_id: str) -> Path:
    return Path(get_task_dir(task_id)) / ".upload" / upload_id


def _metadata_path(task_id: str, upload_id: str) -> Path:
    return _upload_dir(task_id, upload_id) / "metadata.json"


def _read_upload_metadata(task_id: str, upload_id: str) -> dict:
    metadata_path = _metadata_path(task_id, upload_id)
    if not metadata_path.exists():
        raise HTTPException(404, "上传任务不存在或已失效")
    try:
        return json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise HTTPException(500, "上传元数据损坏")


def _normalized_header(value: object) -> str:
    text = str(value).strip().lower().replace("μ", "u").replace("µ", "u")
    return "".join(ch for ch in text if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


def _header_text(value: object) -> str:
    return str(value).strip().lower().replace("μ", "u").replace("µ", "u")


def _frequency_unit(source_column: str) -> Optional[str]:
    text = _header_text(source_column)
    normalized = _normalized_header(source_column)
    if "ghz" in text or normalized.endswith("ghz"):
        return "ghz"
    if "mhz" in text or normalized.endswith("mhz"):
        return "mhz"
    if "khz" in text or normalized.endswith("khz"):
        return "khz"
    if "hz" in text or (normalized.endswith("hz") and not normalized.endswith("mhz")):
        return "hz"
    return None


def _time_unit(source_column: str) -> Optional[str]:
    text = _header_text(source_column)
    normalized = _normalized_header(source_column)
    if "ns" in text or "纳秒" in text or normalized.endswith("ns"):
        return "ns"
    if "ms" in text or "毫秒" in text or normalized.endswith("ms"):
        return "ms"
    if "us" in text or "微秒" in text or normalized.endswith("us"):
        return "us"
    if "seconds" in text or "sec" in text or "秒" in text:
        return "s"
    if normalized.endswith("s") and not normalized.endswith(("us", "ms", "ns")):
        return "s"
    return None


def _angle_to_deg(values: pd.Series, source_column: str) -> pd.Series:
    numeric = pd.to_numeric(values, errors="coerce")
    text = _header_text(source_column)
    normalized = _normalized_header(source_column)
    if "rad" in text or "弧度" in text or normalized.endswith("rad"):
        return numeric * 57.29577951308232
    return numeric


def _build_field_mapping(columns: list[object]) -> dict[str, Optional[str]]:
    mapping: dict[str, Optional[str]] = {}
    for column in columns:
        source = str(column).strip()
        if source in STANDARD_FIELDS:
            mapping[source] = source
        else:
            mapping[source] = FIELD_ALIASES.get(_normalized_header(source))
    return mapping


def _frequency_to_mhz(values: pd.Series, source_column: str) -> pd.Series:
    numeric = pd.to_numeric(values, errors="coerce")
    unit = _frequency_unit(source_column)

    if unit == "ghz":
        return numeric * 1_000
    if unit == "khz":
        return numeric / 1_000
    if unit == "hz":
        return numeric / 1_000_000
    if unit == "mhz":
        return numeric

    # Generic headers such as RF are common in exported PDW data. Values at
    # this scale are Hz, while operational radar frequencies in MHz are
    # normally represented by values in the thousands.
    median = numeric.abs().median()
    if pd.notna(median) and median >= 1_000_000:
        return numeric / 1_000_000
    return numeric


def _time_to_s(
    values: pd.Series,
    source_column: str,
    infer_generic_seconds: bool = False,
) -> tuple[pd.Series, bool]:
    """将各种时间单位统一转为秒(s)。"""
    numeric = pd.to_numeric(values, errors="coerce")
    normalized_name = _normalized_header(source_column)
    unit = _time_unit(source_column)

    if unit == "ns":
        return numeric / 1_000_000_000, False   # ns → s
    if unit == "ms":
        return numeric / 1_000, False            # ms → s
    if unit == "us":
        return numeric / 1_000_000, False        # μs → s
    if unit == "s":
        return numeric, False                     # already s

    # 无明确单位时：中位数 < 0.01 视为秒
    if infer_generic_seconds and normalized_name in {"toa", "到达时间"}:
        return numeric, True
    median = numeric.abs().median()
    if infer_generic_seconds and pd.notna(median) and median < 0.01:
        return numeric, True
    return numeric, False


def _time_to_us(
    values: pd.Series,
    source_column: str,
    infer_generic_seconds: bool = False,
) -> tuple[pd.Series, bool]:
    """将各种时间单位统一转为微秒(μs) — 用于 PW 等非 TOA 字段。"""
    numeric = pd.to_numeric(values, errors="coerce")
    unit = _time_unit(source_column)

    if unit == "ns":
        return numeric / 1_000, False
    if unit == "ms":
        return numeric * 1_000, False
    if unit == "us":
        return numeric, False
    if unit == "s":
        return numeric * 1_000_000, True
    # 无明确单位：中位数 < 0.01 视为秒
    median = numeric.abs().median()
    if infer_generic_seconds and pd.notna(median) and median < 0.01:
        return numeric * 1_000_000, True
    return numeric, False


def _read_csv_file(path: Path) -> pd.DataFrame:
    last_error: Optional[Exception] = None
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return pd.read_csv(path, encoding=encoding)
        except UnicodeDecodeError as exc:
            last_error = exc
        except pd.errors.ParserError as exc:
            logger.exception("CSV parse error for %s", path)
            raise HTTPException(400, "CSV 格式无法解析，请检查文件是否为有效的 CSV 格式")
    logger.exception("CSV encoding error for %s: %s", path, last_error)
    raise HTTPException(400, "CSV 编码无法识别，请使用 UTF-8 或 GB18030 编码保存文件")


def _read_uploaded_file(path: Path, extension: str) -> pd.DataFrame:
    try:
        if extension == ".csv":
            return _read_csv_file(path)
        if extension == ".xlsx":
            return pd.read_excel(path, engine="openpyxl")
        return pd.read_excel(path, engine="xlrd")
    except HTTPException:
        raise
    except ImportError:
        raise HTTPException(500, "缺少 Excel 读取依赖，请安装 openpyxl 和 xlrd")
    except Exception as exc:
        raise HTTPException(400, f"文件无法读取：{exc}")


def _standardize_dataframe(df: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, Optional[str]]]:
    if df.empty:
        raise HTTPException(400, "文件中没有可导入的数据")

    df.columns = [str(column).strip() for column in df.columns]
    mapping = _build_field_mapping(list(df.columns))
    rf_source = next((source for source, target in mapping.items() if target == "rf_MHz"), None)
    pw_source = next((source for source, target in mapping.items() if target == "pw_us"), None)
    toa_source = next((source for source, target in mapping.items() if target == "toa_s"), None)
    doa_source = next((source for source, target in mapping.items() if target == "doa_deg"), None)
    rename_map = {source: target for source, target in mapping.items() if target}
    standardized = df.rename(columns=rename_map)

    duplicate_columns = standardized.columns[standardized.columns.duplicated()].tolist()
    if duplicate_columns:
        raise HTTPException(400, f"多个字段映射到同一标准字段：{', '.join(duplicate_columns)}")

    if "pulse_index" not in standardized.columns:
        standardized.insert(0, "pulse_index", range(1, len(standardized) + 1))

    if "pa_dBm" not in standardized.columns and "amplitude" in standardized.columns:
        standardized["pa_dBm"] = standardized["amplitude"]

    missing = sorted(REQUIRED_FIELDS - set(standardized.columns))
    if missing:
        raise HTTPException(400, f"缺少必要 PDW 字段：{', '.join(missing)}")

    if rf_source:
        standardized["rf_MHz"] = _frequency_to_mhz(standardized["rf_MHz"], rf_source)
    pw_was_seconds = False
    if pw_source:
        standardized["pw_us"], pw_was_seconds = _time_to_us(
            standardized["pw_us"],
            pw_source,
            infer_generic_seconds=True,
        )
    if toa_source:
        standardized["toa_s"], _ = _time_to_s(
            standardized["toa_s"],
            toa_source,
            infer_generic_seconds=True,  # TOA 列如无单位后缀则默认视为秒
        )
    if doa_source:
        standardized["doa_deg"] = _angle_to_deg(standardized["doa_deg"], doa_source)

    for field in REQUIRED_FIELDS | {"pulse_index", "amplitude"}:
        if field in standardized.columns:
            standardized[field] = pd.to_numeric(standardized[field], errors="coerce")

    invalid_rows = standardized[list(REQUIRED_FIELDS)].isna().any(axis=1)
    if invalid_rows.all():
        raise HTTPException(400, "必要 PDW 字段没有有效数值")
    standardized = standardized.loc[~invalid_rows]

    ordered_fields = [field for field in STANDARD_FIELDS if field in standardized.columns]
    extra_fields = [field for field in standardized.columns if field not in ordered_fields]
    return standardized[ordered_fields + extra_fields], mapping


def _extract_toa_seconds(row: dict, fieldnames: list[str] | set[str] | None = None) -> Optional[float]:
    """从 CSV 行提取 TOA 并统一换算为秒，兼容 toa_s（秒）和 toa_us（微秒）。

    旧版 CSV 可能用 toa_us 列，需 ÷1e6 转秒才能与 toa_min/toa_max（秒）比较。
    fieldnames 用于判断列名（避免对 toa_us 值误当秒）。
    """
    fields_set = set(fieldnames) if fieldnames else set()
    try:
        if "toa_s" in fields_set or ("toa_s" not in fields_set and "toa_us" not in fields_set):
            val = row.get("toa_s")
            if val is not None:
                return float(val)
        if "toa_us" in fields_set or "toa_s" not in fields_set:
            val = row.get("toa_us")
            if val is not None:
                return float(val) / 1_000_000.0
        # 兜底：哪个列有值用哪个，toa_us 需 ÷1e6
        val_s = row.get("toa_s")
        if val_s is not None:
            return float(val_s)
        val_us = row.get("toa_us")
        if val_us is not None:
            return float(val_us) / 1_000_000.0
    except (TypeError, ValueError):
        return None
    return None


def _matches_filters(
    toa: float,
    rf: float,
    pw: float,
    doa: float,
    pa: float,
    toa_min: Optional[float] = None,
    toa_max: Optional[float] = None,
    rf_min: Optional[float] = None,
    rf_max: Optional[float] = None,
    pw_min: Optional[float] = None,
    pw_max: Optional[float] = None,
    doa_min: Optional[float] = None,
    doa_max: Optional[float] = None,
    pa_min: Optional[float] = None,
    pa_max: Optional[float] = None,
) -> bool:
    return not (
        (toa_min is not None and toa < toa_min)
        or (toa_max is not None and toa > toa_max)
        or (rf_min is not None and rf < rf_min)
        or (rf_max is not None and rf > rf_max)
        or (pw_min is not None and pw < pw_min)
        or (pw_max is not None and pw > pw_max)
        or (doa_min is not None and doa < doa_min)
        or (doa_max is not None and doa > doa_max)
        or (pa_min is not None and pa < pa_min)
        or (pa_max is not None and pa > pa_max)
    )


def _densest_window(toa_values: np.ndarray, max_points: int) -> tuple[Optional[float], Optional[float], int]:
    """找到包含 ≤ max_points 的最密集连续脉冲窗口。

    按 TOA 排序后，滑动 N 个连续点的窗口，取时间跨度最小的 = 脉冲密度最高的那段。
    返回值 (start_toa, end_toa, count)。若总点数 ≤ max_points 则返回全部。
    """
    if len(toa_values) == 0:
        return None, None, 0
    if len(toa_values) <= max_points:
        return float(toa_values[0]), float(toa_values[-1]), len(toa_values)

    toa = np.asarray(toa_values, dtype=np.float64)
    toa.sort()
    best_span = float("inf")
    best_start = best_end = 0.0
    n_max = len(toa) - max_points + 1
    for i in range(n_max):
        span = toa[i + max_points - 1] - toa[i]
        if span < best_span:
            best_span = span
            best_start = float(toa[i])
            best_end = float(toa[i + max_points - 1])
    return best_start, best_end, max_points


def _has_filters(*values: Optional[float]) -> bool:
    return any(value is not None for value in values)


def _count_csv_rows(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.reader(source)
        try:
            next(reader)
        except StopIteration:
            return 0
        return sum(1 for _ in reader)


def _task_csv_path(task_id: str) -> Optional[Path]:
    task_dir = Path(get_task_dir(task_id))
    candidates = [
        task_dir / "standard" / "filtered_pdw.csv",
        task_dir / "standard" / "standard_pdw.csv",
        task_dir / "raw" / "pdw_sample_100k.csv",
    ]
    raw_dir = task_dir / "raw"
    if raw_dir.exists():
        candidates.extend(sorted(raw_dir.glob("*.csv"), key=lambda path: path.stat().st_mtime, reverse=True))

    candidates.append(Path(settings.STORAGE_ROOT) / "sample_data" / "pdw_sample_100k.csv")

    for path in candidates:
        if path.exists():
            return path


def _active_dataset(task_id: str) -> dict[str, Any]:
    """返回活动数据集的路径、记录数和数据源标识。

    图表、表格、统计和分析输入统一通过此函数确定当前活动数据。
    """
    task_dir = Path(get_task_dir(task_id))
    filtered = task_dir / "standard" / "filtered_pdw.csv"
    standard = task_dir / "standard" / "standard_pdw.csv"

    if filtered.exists():
        return {
            "path": str(filtered),
            "record_count": _count_csv_rows(filtered),
            "source": "filtered",
            "filter_active": True,
        }
    if standard.exists():
        return {
            "path": str(standard),
            "record_count": _count_csv_rows(standard),
            "source": "standard",
            "filter_active": False,
        }
    raise HTTPException(404, "任务无可用的活动数据")
    return None


def _task_standard_csv_path(task_id: str) -> Optional[Path]:
    path = Path(get_task_dir(task_id)) / "standard" / "standard_pdw.csv"
    return path if path.exists() else None


def _task_filtered_csv_path(task_id: str) -> Path:
    return Path(get_task_dir(task_id)) / "standard" / "filtered_pdw.csv"


def _task_filter_meta_path(task_id: str) -> Path:
    return Path(get_task_dir(task_id)) / "standard" / "active_filter.json"


def _compute_stats_meta(standardized: pd.DataFrame, standard_dir: Path) -> dict:
    """在 complete_upload 内存中 DataFrame 还在时，用 pandas 向量化预计算统计元数据。

    后续 statistics / charts 端点直接读 JSON，无需再全量扫描 CSV。
    """
    toa = standardized["toa_s"].to_numpy(dtype=float)
    dense_start, dense_end, dense_count = _densest_window(toa, settings.MAX_CHART_POINTS)
    meta = {
        "total_pulses": int(len(standardized)),
        "valid_pulses": int(len(standardized)),
        "abnormal_pulses": 0,
        "rf_range_MHz": [float(standardized["rf_MHz"].min()), float(standardized["rf_MHz"].max())],
        "pw_range_us": [float(standardized["pw_us"].min()), float(standardized["pw_us"].max())],
        "pa_range_dBm": [float(standardized["pa_dBm"].min()), float(standardized["pa_dBm"].max())],
        "doa_range_deg": [float(standardized["doa_deg"].min()), float(standardized["doa_deg"].max())],
        "time_span_s": [float(toa.min()), float(toa.max())],
        "dense_window": {"start": dense_start, "end": dense_end, "count": dense_count},
        "missing_fields": [],
        "duplicate_count": 0,
    }
    meta_path = standard_dir / "stats_meta.json"
    meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return meta


def _read_stats_meta(task_id: str) -> Optional[dict]:
    """尝试读取预计算的统计元数据。不存在返回 None。"""
    task_dir = Path(get_task_dir(task_id))
    meta_path = task_dir / "standard" / "stats_meta.json"
    if not meta_path.exists():
        return None
    try:
        return json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _clean_csv_row(row: dict) -> dict:
    clean = {}
    for key, value in row.items():
        try:
            clean[key] = float(value) if "." in value or "e" in value.lower() else int(value)
        except Exception:
            clean[key] = value
    return clean


def _convert_display_units(row: dict) -> dict:
    """将存储单位转为显示单位。兼容新旧列名。"""
    out = dict(row)
    # TOA: toa_s (秒) → ms (×1000) 或 旧 toa_us (微秒) → ms (÷1000)
    if "toa_s" in out:
        try:
            out["toa_s"] = float(out["toa_s"]) * 1000.0
        except (ValueError, TypeError):
            pass
    elif "toa_us" in out:
        try:
            out["toa_us"] = float(out["toa_us"]) / 1000.0
        except (ValueError, TypeError):
            pass
    # RF: MHz → GHz (÷1000)
    if "rf_MHz" in out:
        try:
            out["rf_MHz"] = float(out["rf_MHz"]) / 1000.0
        except (ValueError, TypeError):
            pass
    return out


@router.post("/quick-import-sample", response_model=QuickImportSampleResponse)
def quick_import_sample(task_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user), _owner: User = Depends(require_task_owner())):
    """快速导入示例数据到任务目录（开发/测试用）。

    与分片上传 complete 走相同的"raw → 标准化 → standard_pdw.csv + stats_meta.json"流程，
    保证导入后任务立即可被一键分析消费（避免只复制 raw 却缺 standard_pdw.csv 的不一致）。
    """
    import shutil
    task = db.query(Task).filter(Task.task_id == task_id).first()
    if not task:
        raise HTTPException(404, "分析任务不存在")
    dirs = ensure_task_dirs(task_id)
    sample_src = Path(settings.STORAGE_ROOT) / "sample_data" / "pdw_sample_100k.csv"
    if not sample_src.exists():
        raise HTTPException(404, "示例数据文件不存在，请先运行 scripts/generate_pdw_data.py")

    raw_dir = Path(dirs["raw"])
    standard_dir = Path(dirs["standard"])
    raw_path = raw_dir / "pdw_sample_100k.csv"
    standard_path = standard_dir / "standard_pdw.csv"
    stats_path = standard_dir / "stats_meta.json"
    filtered_path = standard_dir / "filtered_pdw.csv"

    # 写到 staging，校验通过后原子换入，失败时回滚（与 complete_upload 一致的容错语义）
    staging = raw_dir / f".quick-import-stage-{task_id}"
    staging_raw = staging / "raw.csv"
    staging_standard = staging / "standard_pdw.csv"
    staging_stats = staging / "stats_meta.json"
    backup_dir = staging / "backup"
    staging.mkdir(parents=True, exist_ok=True)
    backup_dir.mkdir(parents=True, exist_ok=True)
    installed: list[Path] = []
    backups: dict[Path, Path] = {}
    try:
        shutil.copy(sample_src, staging_raw)
        file_size = staging_raw.stat().st_size
        dataframe = _read_uploaded_file(staging_raw, ".csv")
        standardized, field_mapping = _standardize_dataframe(dataframe)
        with staging_standard.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(standardized.columns.tolist())
            writer.writerows(standardized.itertuples(index=False, name=None))
        _compute_stats_meta(standardized, staging)

        data_file = db.query(DataFile).filter(DataFile.task_id == task_id).first()
        if not data_file:
            data_file = DataFile(task_id=task_id)
            db.add(data_file)
        data_file.file_name = sample_src.name
        data_file.file_type = "csv"
        data_file.file_path = str(raw_path)
        data_file.file_size = file_size
        data_file.record_count = len(standardized)
        data_file.field_mapping = json.dumps(field_mapping, ensure_ascii=False)
        data_file.import_status = "imported"
        task.status = "data_imported"
        db.flush()

        replacements = [(staging_raw, raw_path), (staging_standard, standard_path), (staging_stats, stats_path)]
        targets_to_preserve = [target for _s, target in replacements]
        if filtered_path.exists():
            targets_to_preserve.append(filtered_path)
        for index, target in enumerate(targets_to_preserve):
            if target.exists():
                backup = backup_dir / f"{index:02d}-{target.name}"
                target.replace(backup)
                backups[target] = backup
        for source, target in replacements:
            source.replace(target)
            installed.append(target)
        db.commit()
    except Exception:
        db.rollback()
        for target in reversed(installed):
            target.unlink(missing_ok=True)
        for target, backup in backups.items():
            if backup.exists():
                backup.replace(target)
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    return {"message": "示例数据已导入", "task_id": task_id, "file": str(raw_path)}


@router.post("/upload/init", response_model=UploadInitResponse, status_code=201)
def init_upload(task_id: str, data: UploadInitRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user), _owner: User = Depends(require_task_owner())):
    task = db.query(Task).filter(Task.task_id == task_id).first()
    if not task:
        raise HTTPException(404, "分析任务不存在")
    extension = Path(data.file_name).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise HTTPException(400, "仅支持 CSV、XLSX 和 XLS 文件")
    if data.file_size <= 0:
        raise HTTPException(400, "文件为空")
    if data.file_size > settings.MAX_FILE_SIZE_BYTES:
        raise HTTPException(413, "文件过大（最大 2GB）")

    upload_id = generate_upload_id()
    total_chunks = max(1, (data.file_size + settings.CHUNK_SIZE_BYTES - 1) // settings.CHUNK_SIZE_BYTES)
    ensure_task_dirs(task_id)
    upload_dir = _upload_dir(task_id, upload_id)
    upload_dir.mkdir(parents=True, exist_ok=False)
    metadata = {
        "upload_id": upload_id,
        "task_id": task_id,
        "file_name": Path(data.file_name).name,
        "file_size": data.file_size,
        "file_md5": data.file_md5,
        "extension": extension,
        "total_chunks": total_chunks,
    }
    _metadata_path(task_id, upload_id).write_text(
        json.dumps(metadata, ensure_ascii=False),
        encoding="utf-8",
    )

    return UploadInitResponse(
        upload_id=upload_id,
        chunk_size=settings.CHUNK_SIZE_BYTES,
        total_chunks=total_chunks,
    )


@router.post("/upload/{upload_id}/chunk", response_model=ChunkResponse)
def upload_chunk(
    task_id: str,
    upload_id: str,
    index: int = Query(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user), _owner: User = Depends(require_task_owner()),
):
    metadata = _read_upload_metadata(task_id, upload_id)
    if index < 0 or index >= metadata["total_chunks"]:
        raise HTTPException(400, "分片序号无效")

    upload_dir = _upload_dir(task_id, upload_id)
    chunk_path = upload_dir / f"chunk_{index:06d}"
    temp_chunk_path = chunk_path.with_name(chunk_path.name + ".part")
    if index == metadata["total_chunks"] - 1:
        allowed_bytes = metadata["file_size"] - settings.CHUNK_SIZE_BYTES * index
    else:
        allowed_bytes = settings.CHUNK_SIZE_BYTES
    written = 0
    try:
        with temp_chunk_path.open("wb") as output:
            while block := file.file.read(1024 * 1024):
                written += len(block)
                if written > allowed_bytes:
                    raise HTTPException(413, "分片大小超过允许值")
                output.write(block)
        temp_chunk_path.replace(chunk_path)
    except Exception:
        temp_chunk_path.unlink(missing_ok=True)
        raise

    uploaded_chunks = sorted(
        int(index_text)
        for path in upload_dir.glob("chunk_*")
        if (index_text := path.name.removeprefix("chunk_")).isdigit()
    )
    progress = round(len(uploaded_chunks) / metadata["total_chunks"] * 100, 2)
    return ChunkResponse(
        index=index,
        uploaded=True,
        uploaded_chunks=uploaded_chunks,
        progress_percent=progress,
    )


@router.post("/upload/{upload_id}/complete", response_model=UploadCompleteResponse)
def complete_upload(task_id: str, upload_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user), _owner: User = Depends(require_task_owner())):
    task = db.query(Task).filter(Task.task_id == task_id).first()
    if not task:
        raise HTTPException(404, "分析任务不存在")

    metadata = _read_upload_metadata(task_id, upload_id)
    upload_dir = _upload_dir(task_id, upload_id)
    chunk_paths = [upload_dir / f"chunk_{index:06d}" for index in range(metadata["total_chunks"])]
    missing_chunks = [index for index, path in enumerate(chunk_paths) if not path.exists()]
    if missing_chunks:
        raise HTTPException(400, f"上传不完整，缺少分片：{missing_chunks}")

    dirs = ensure_task_dirs(task_id)
    raw_path = Path(dirs["raw"]) / metadata["file_name"]
    standard_dir = Path(dirs["standard"])
    standard_path = standard_dir / "standard_pdw.csv"
    stats_path = standard_dir / "stats_meta.json"
    filtered_path = standard_dir / "filtered_pdw.csv"
    staging_dir = upload_dir / "staging"
    staging_raw_path = staging_dir / "raw" / metadata["file_name"]
    staging_standard_dir = staging_dir / "standard"
    staging_standard_path = staging_standard_dir / "standard_pdw.csv"
    staging_stats_path = staging_standard_dir / "stats_meta.json"
    backup_dir = staging_dir / "backup"
    staging_raw_path.parent.mkdir(parents=True, exist_ok=True)
    staging_standard_dir.mkdir(parents=True, exist_ok=True)
    backup_dir.mkdir(parents=True, exist_ok=True)
    installed_targets: list[Path] = []
    backups: dict[Path, Path] = {}
    try:
        digest = MD5()
        with staging_raw_path.open("wb") as merged:
            for chunk_path in chunk_paths:
                with chunk_path.open("rb") as chunk:
                    while block := chunk.read(1024 * 1024):
                        digest.update(block)
                        merged.write(block)
        if staging_raw_path.stat().st_size != metadata["file_size"]:
            raise HTTPException(400, "合并后的文件大小与原文件不一致")
        expected_md5 = str(metadata.get("file_md5") or "").strip().lower()
        if expected_md5 and digest.hexdigest().lower() != expected_md5:
            raise HTTPException(400, "文件 MD5 校验失败")
        dataframe = _read_uploaded_file(staging_raw_path, metadata["extension"])
        standardized, field_mapping = _standardize_dataframe(dataframe)
        # 用 csv.writer 替代 pandas to_csv，快 3~5 倍（绕过 pandas 逐元素 repr）
        with staging_standard_path.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(standardized.columns.tolist())
            writer.writerows(standardized.itertuples(index=False, name=None))

        # 预计算统计元数据（内存中 DataFrame 还在，pandas 向量化 O(N) 一次）
        _compute_stats_meta(standardized, staging_standard_dir)

        data_file = db.query(DataFile).filter(DataFile.task_id == task_id).first()
        if not data_file:
            data_file = DataFile(task_id=task_id)
            db.add(data_file)
        data_file.file_name = metadata["file_name"]
        data_file.file_type = metadata["extension"].lstrip(".")
        data_file.file_path = str(raw_path)
        data_file.file_size = metadata["file_size"]
        data_file.record_count = len(standardized)
        data_file.field_mapping = json.dumps(field_mapping, ensure_ascii=False)
        data_file.import_status = "imported"
        task.status = "data_imported"
        db.flush()

        # 所有内容已在 staging 中验证。保留旧文件备份，若原子换入或
        # 数据库提交失败，except 会恢复到上一个可用数据集。
        replacements = [
            (staging_raw_path, raw_path),
            (staging_standard_path, standard_path),
            (staging_stats_path, stats_path),
        ]
        targets_to_preserve = [target for _source, target in replacements]
        if filtered_path.exists():
            targets_to_preserve.append(filtered_path)
        for index, target in enumerate(targets_to_preserve):
            if target.exists():
                backup = backup_dir / f"{index:02d}-{target.name}"
                target.replace(backup)
                backups[target] = backup
        for source, target in replacements:
            source.replace(target)
            installed_targets.append(target)
        db.commit()
    except Exception:
        db.rollback()
        for target in reversed(installed_targets):
            target.unlink(missing_ok=True)
        for target, backup in backups.items():
            if backup.exists():
                backup.replace(target)
        raise
    finally:
        shutil.rmtree(upload_dir, ignore_errors=True)

    return UploadCompleteResponse(
        upload_id=upload_id,
        status="completed",
        task_id=task_id,
        file_name=metadata["file_name"],
        file_type=metadata["extension"].lstrip("."),
        file_size=metadata["file_size"],
        record_count=len(standardized),
        fields=[str(field) for field in dataframe.columns],
        field_mapping=field_mapping,
    )


@router.get("/data/preview", response_model=DataPreviewResponse)
def data_preview(
    task_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=1000),
    toa_min: float = Query(None), toa_max: float = Query(None),
    rf_min: float = Query(None), rf_max: float = Query(None),
    pw_min: float = Query(None), pw_max: float = Query(None),
    doa_min: float = Query(None), doa_max: float = Query(None),
    pa_min: float = Query(None), pa_max: float = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user), _owner: User = Depends(require_task_owner()),
):
    csv_path = _task_csv_path(task_id)
    if not csv_path:
        return {"data": [], "pagination": {"page": page, "page_size": page_size, "total": 0, "total_pages": 0}, "fields": [], "mapped_fields": {}}

    # 过滤参数从显示单位转为存储单位：TOA ms→s, RF GHz→MHz
    _toa_min = toa_min / 1000.0 if toa_min is not None else None
    _toa_max = toa_max / 1000.0 if toa_max is not None else None
    _rf_min = rf_min * 1000.0 if rf_min is not None else None
    _rf_max = rf_max * 1000.0 if rf_max is not None else None

    filtered = _has_filters(toa_min, toa_max, rf_min, rf_max, pw_min, pw_max, doa_min, doa_max, pa_min, pa_max)
    # 使用活动数据集的行数作为默认 total（与图表/统计一致）
    try:
        dataset = _active_dataset(task_id)
        known_total = dataset["record_count"]
    except HTTPException:
        known_total = None
    start_index = (page - 1) * page_size
    rows = []; fields = []; total_matched = 0
    with open(csv_path, "r", encoding="utf-8", errors="replace") as f:
        reader = csv.DictReader(f)
        fields = [{"name": fn, "type": "string"} for fn in (reader.fieldnames or [])]
        for row_index, row in enumerate(reader):
            if not filtered:
                if row_index < start_index:
                    continue
                if len(rows) < page_size:
                    rows.append(_convert_display_units(row))
                    continue
                break

            try:
                toa_val = _extract_toa_seconds(row, reader.fieldnames)
                if toa_val is None:
                    continue
                toa = toa_val; rf = float(row.get("rf_MHz", 0))
                pw = float(row.get("pw_us", 0)); pa = float(row.get("pa_dBm", 0))
                doa = float(row.get("doa_deg", 0))
            except Exception:
                continue
            if not _matches_filters(
                toa, rf, pw, doa, pa,
                _toa_min, _toa_max, _rf_min, _rf_max, pw_min, pw_max,
                doa_min, doa_max, pa_min, pa_max,
            ):
                continue

            total_matched += 1
            if total_matched > start_index and len(rows) < page_size:
                rows.append(_convert_display_units(row))

    total = total_matched if filtered else (known_total or start_index + len(rows))

    return {
        "data": rows,
        "pagination": {"page": page, "page_size": page_size, "total": total, "total_pages": max(1, (total + page_size - 1) // page_size)},
        "fields": fields, "mapped_fields": {},
    }


@router.post("/data/filter", response_model=DataFilterResponse)
def apply_data_filter(
    task_id: str,
    toa_min: float = Query(None), toa_max: float = Query(None),
    rf_min: float = Query(None), rf_max: float = Query(None),
    pw_min: float = Query(None), pw_max: float = Query(None),
    doa_min: float = Query(None), doa_max: float = Query(None),
    pa_min: float = Query(None), pa_max: float = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user), _owner: User = Depends(require_task_owner()),
):
    task = db.query(Task).filter(Task.task_id == task_id).first()
    if not task:
        raise HTTPException(404, "analysis task not found")

    source_path = _task_standard_csv_path(task_id)
    if not source_path:
        raise HTTPException(404, "standardized data file not found; please import data again")

    if not _has_filters(toa_min, toa_max, rf_min, rf_max, pw_min, pw_max, doa_min, doa_max, pa_min, pa_max):
        raise HTTPException(400, "please set at least one filter condition")

    # 过滤参数从显示单位转为存储单位
    _toa_min = toa_min / 1000.0 if toa_min is not None else None
    _toa_max = toa_max / 1000.0 if toa_max is not None else None
    _rf_min = rf_min * 1000.0 if rf_min is not None else None
    _rf_max = rf_max * 1000.0 if rf_max is not None else None

    filtered_path = _task_filtered_csv_path(task_id)
    temp_path = filtered_path.with_suffix(".csv.part")
    matched = 0
    with source_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as source:
        reader = csv.DictReader(source)
        fieldnames = [(field or "").lstrip("\ufeff") for field in (reader.fieldnames or [])]
        with temp_path.open("w", encoding="utf-8-sig", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=fieldnames)
            writer.writeheader()
            for row in reader:
                try:
                    toa_val = _extract_toa_seconds(row, fieldnames)
                    if toa_val is None:
                        continue
                    toa = toa_val; rf = float(row.get("rf_MHz", 0))
                    pw = float(row.get("pw_us", 0)); pa = float(row.get("pa_dBm", 0))
                    doa = float(row.get("doa_deg", 0))
                except Exception:
                    continue
                if not _matches_filters(
                    toa, rf, pw, doa, pa,
                    _toa_min, _toa_max, _rf_min, _rf_max, pw_min, pw_max,
                    doa_min, doa_max, pa_min, pa_max,
                ):
                    continue
                writer.writerow(row)
                matched += 1

    temp_path.replace(filtered_path)
    _task_filter_meta_path(task_id).write_text(
        json.dumps({
            "source_file": str(source_path),
            "filtered_file": str(filtered_path),
            "record_count": matched,
            "filters": {
                "toa_min": toa_min, "toa_max": toa_max,
                "rf_min": rf_min, "rf_max": rf_max,
                "pw_min": pw_min, "pw_max": pw_max,
                "doa_min": doa_min, "doa_max": doa_max,
                "pa_min": pa_min, "pa_max": pa_max,
            },
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    task.status = "data_imported"
    db.commit()
    return {
        "task_id": task_id,
        "active_file": str(filtered_path),
        "record_count": matched,
        "message": "filtered data is now active for this task",
    }


@router.delete("/data/filter", response_model=DataFilterClearResponse)
def clear_data_filter(task_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user), _owner: User = Depends(require_task_owner())):
    task = db.query(Task).filter(Task.task_id == task_id).first()
    if not task:
        raise HTTPException(404, "analysis task not found")
    filtered_path = _task_filtered_csv_path(task_id)
    meta_path = _task_filter_meta_path(task_id)
    if filtered_path.exists():
        filtered_path.unlink()
    if meta_path.exists():
        meta_path.unlink()
    task.status = "data_imported"
    db.commit()
    return {"task_id": task_id, "message": "task data filter cleared"}


@router.get("/data/statistics", response_model=DataStatisticsResponse)
def data_statistics(
    task_id: str,
    toa_min: float = Query(None), toa_max: float = Query(None),
    rf_min: float = Query(None), rf_max: float = Query(None),
    pw_min: float = Query(None), pw_max: float = Query(None),
    doa_min: float = Query(None), doa_max: float = Query(None),
    pa_min: float = Query(None), pa_max: float = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user), _owner: User = Depends(require_task_owner()),
):
    # 无 filter 时：优先读预计算的 stats_meta.json（<50ms），避免全量扫描 CSV
    filtered = _has_filters(toa_min, toa_max, rf_min, rf_max, pw_min, pw_max, doa_min, doa_max, pa_min, pa_max)
    if not filtered:
        meta = _read_stats_meta(task_id)
        if meta:
            ts = meta["time_span_s"]
            rf = meta["rf_range_MHz"]
            return DataStatisticsResponse(
                task_id=task_id,
                total_pulses=meta["total_pulses"], valid_pulses=meta["valid_pulses"],
                abnormal_pulses=meta.get("abnormal_pulses", 0),
                time_span_s=[round(ts[0] * 1000, 4), round(ts[1] * 1000, 4)],  # s→ms
                rf_range_MHz=[round(rf[0] / 1000, 4), round(rf[1] / 1000, 4)],  # MHz→GHz
                pw_range_us=meta["pw_range_us"], pa_range_dBm=meta["pa_range_dBm"],
                doa_range_deg=meta["doa_range_deg"],
                missing_fields=meta.get("missing_fields", []),
                duplicate_count=meta.get("duplicate_count", 0),
            )

    csv_path = _task_csv_path(task_id)
    if not csv_path:
        return DataStatisticsResponse(
            task_id=task_id, total_pulses=0, valid_pulses=0, abnormal_pulses=0,
            time_span_s=[0,0], rf_range_MHz=[0,0], pw_range_us=[0,0],
            pa_range_dBm=[0,0], doa_range_deg=[0,0], missing_fields=[], duplicate_count=0)

    # 过滤参数从显示单位转为存储单位
    _toa_min = toa_min / 1000.0 if toa_min is not None else None
    _toa_max = toa_max / 1000.0 if toa_max is not None else None
    _rf_min = rf_min * 1000.0 if rf_min is not None else None
    _rf_max = rf_max * 1000.0 if rf_max is not None else None

    total = 0
    rf_min_v = rf_max_v = None
    pw_min_v = pw_max_v = None
    pa_min_v = pa_max_v = None
    doa_min_v = doa_max_v = None
    toa_min_v = toa_max_v = None
    with open(csv_path, "r", encoding="utf-8", errors="replace") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                rf = float(row.get("rf_MHz", row.get("RF_MHz", 0)))
                pw = float(row.get("pw_us", row.get("PW_us", 0)))
                pa = float(row.get("pa_dBm", row.get("PA_dBm", 0)))
                doa = float(row.get("doa_deg", row.get("DOA_deg", 0)))
                toa_raw = float(row.get("toa_s", row.get("toa_us", 0)))
                # 统一为秒：旧 toa_us（μs）→秒
                if "toa_s" not in (reader.fieldnames or []) and "toa_us" in (reader.fieldnames or []):
                    toa = toa_raw / 1_000_000.0
                else:
                    toa = toa_raw
                if not _matches_filters(
                    toa, rf, pw, doa, pa,
                    _toa_min, _toa_max, _rf_min, _rf_max, pw_min, pw_max,
                    doa_min, doa_max, pa_min, pa_max,
                ):
                    continue
                total += 1
                rf_min_v = rf if rf_min_v is None else min(rf_min_v, rf)
                rf_max_v = rf if rf_max_v is None else max(rf_max_v, rf)
                pw_min_v = pw if pw_min_v is None else min(pw_min_v, pw)
                pw_max_v = pw if pw_max_v is None else max(pw_max_v, pw)
                pa_min_v = pa if pa_min_v is None else min(pa_min_v, pa)
                pa_max_v = pa if pa_max_v is None else max(pa_max_v, pa)
                doa_min_v = doa if doa_min_v is None else min(doa_min_v, doa)
                doa_max_v = doa if doa_max_v is None else max(doa_max_v, doa)
                toa_min_v = toa if toa_min_v is None else min(toa_min_v, toa)
                toa_max_v = toa if toa_max_v is None else max(toa_max_v, toa)
            except (TypeError, ValueError, KeyError):
                continue

    # 转为显示单位：TOA s→ms, RF MHz→GHz
    return DataStatisticsResponse(
        task_id=task_id, total_pulses=total, valid_pulses=total, abnormal_pulses=0,
        time_span_s=[round((toa_min_v or 0) * 1000, 4), round((toa_max_v or 0) * 1000, 4)],
        rf_range_MHz=[round((rf_min_v or 0) / 1000, 4), round((rf_max_v or 0) / 1000, 4)],
        pw_range_us=[round(pw_min_v or 0, 4), round(pw_max_v or 0, 4)],
        pa_range_dBm=[round(pa_min_v or 0, 4), round(pa_max_v or 0, 4)],
        doa_range_deg=[round(doa_min_v or 0, 4), round(doa_max_v or 0, 4)],
        missing_fields=[], duplicate_count=0)


@router.get("/data/charts", response_model=ChartDataResponse)
def chart_data(
    task_id: str,
    view_mode: str | None = Query(None),
    batch_index: int = Query(0),
    batch_size: int = Query(50_000),
    anchor_toa: float = Query(None),
    toa_min: float = Query(None), toa_max: float = Query(None),
    rf_min: float = Query(None), rf_max: float = Query(None),
    pw_min: float = Query(None), pw_max: float = Query(None),
    doa_min: float = Query(None), doa_max: float = Query(None),
    pa_min: float = Query(None), pa_max: float = Query(None),
    db: Session = Depends(get_db), user: User = Depends(get_current_user), _owner: User = Depends(require_task_owner()),
):
    csv_path = _task_csv_path(task_id)
    if not csv_path:
        df = pd.DataFrame(columns=[
            "pulse_index", "toa_s", "rf_MHz", "pw_us", "pa_dBm", "doa_deg",
        ])
    else:
        df = pd.read_csv(csv_path, usecols=lambda c: c in (
            "pulse_index", "toa_s", "toa_us", "rf_MHz", "pw_us", "pa_dBm", "doa_deg"
        ))
    if "toa_s" not in df.columns and "toa_us" in df.columns:
        df["toa_s"] = pd.to_numeric(df["toa_us"], errors="coerce") / 1_000_000.0

    # 保留原有的非 TOA 条件过滤，然后对候选数据做稳定批次/窗口选择。
    mask = pd.Series(True, index=df.index, dtype=bool)
    if rf_min is not None and "rf_MHz" in df.columns:
        mask &= df["rf_MHz"] >= rf_min * 1000.0
    if rf_max is not None and "rf_MHz" in df.columns:
        mask &= df["rf_MHz"] <= rf_max * 1000.0  # GHz → MHz
    if pw_min is not None and "pw_us" in df.columns:
        mask &= df["pw_us"] >= pw_min
    if pw_max is not None and "pw_us" in df.columns:
        mask &= df["pw_us"] <= pw_max
    if doa_min is not None and "doa_deg" in df.columns:
        mask &= df["doa_deg"] >= doa_min
    if doa_max is not None and "doa_deg" in df.columns:
        mask &= df["doa_deg"] <= doa_max
    if pa_min is not None and "pa_dBm" in df.columns:
        mask &= df["pa_dBm"] >= pa_min
    if pa_max is not None and "pa_dBm" in df.columns:
        mask &= df["pa_dBm"] <= pa_max

    effective_mode = view_mode or (
        "window" if toa_min is not None or toa_max is not None else "batch"
    )
    try:
        selection = select_chart_rows(
            df[mask],
            view_mode=effective_mode,
            batch_index=batch_index,
            batch_size=batch_size,
            toa_min_ms=toa_min,
            toa_max_ms=toa_max,
            anchor_toa_ms=anchor_toa,
            limit=settings.MAX_CHART_POINTS,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    sub = selection.frame

    # 构建 chart 数据（向量化，原始数据不做任何降采样）
    # 显示单位转换：TOA s→ms (×1000), RF MHz→GHz (÷1000)
    toa_v = sub["toa_s"].to_numpy(dtype=float) * 1000.0
    rf_v = sub["rf_MHz"].to_numpy(dtype=float) / 1000.0
    pw_v = sub["pw_us"].to_numpy(dtype=float)
    pa_v = sub["pa_dBm"].to_numpy(dtype=float)
    doa_v = sub["doa_deg"].to_numpy(dtype=float)

    rf_toa = np.column_stack([toa_v, rf_v]).tolist()
    pw_toa = np.column_stack([toa_v, pw_v]).tolist()
    pa_toa = np.column_stack([toa_v, pa_v]).tolist()
    doa_toa = np.column_stack([toa_v, doa_v]).tolist()
    rf_pw = np.column_stack([rf_v, pw_v]).tolist()
    rf_doa = np.column_stack([rf_v, doa_v]).tolist()

    # DTOA：差分，附带 TOA 时间轴（单位 ms）
    if len(toa_v) > 1:
        dtoa_pri = np.column_stack([toa_v[:-1], np.round(np.diff(toa_v), 4)]).tolist()
    else:
        dtoa_pri = []

    return {
        "rf_toa": rf_toa,
        "pw_toa": pw_toa,
        "pa_toa": pa_toa,
        "doa_toa": doa_toa,
        "rf_pw": rf_pw,
        "rf_doa": rf_doa,
        "dtoa_pri": dtoa_pri,
        "meta": selection.meta,
    }


@router.put("/data/field-mapping", response_model=DataFieldMappingResponse)
def update_field_mapping(task_id: str, data: FieldMappingUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user), _owner: User = Depends(require_task_owner())):
    df = db.query(DataFile).filter(DataFile.task_id == task_id).first()
    if not df:
        df = DataFile(task_id=task_id, file_name="pdw_sample_100k.csv", file_type="csv", import_status="imported")
        db.add(df)
    import json
    df.field_mapping = json.dumps(data.mapping)
    db.commit()
    return {"mapping": data.mapping}
