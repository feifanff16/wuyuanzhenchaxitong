from __future__ import annotations

import argparse
import ast
import contextlib
import csv
import io
import math
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from connect_select_pro import connect_select_pro

DEFAULT_COLUMN_NAMES = ["RadarID", "TOA", "DOA", "CF", "PW", "PA"]
PARAM_NAMES = ("PRI", "RF", "PW", "DOA", "PA")
DB_FIELDS = {
    "PRI": "pri_value",
    "RF": "rf_value",
    "PW": "pw_value",
    "DOA": "doa_value",
    "PA": "pa_value",
}


def _bounded_cli_args(argv: Sequence[str] | None, max_args: int = 32, max_len: int = 4096) -> list[str]:
    """Return bounded CLI values; used only by the standalone test copy."""
    source = list(argv) if argv is not None else list(getattr(sys, "argv", [])[1:])
    if len(source) > max_args:
        raise ValueError(f"too many command line arguments: {len(source)} > {max_args}")
    bounded: list[str] = []
    for value in source:
        text = str(value)
        if len(text) > max_len:
            raise ValueError("command line argument is too long")
        bounded.append(text)
    return bounded


def _console_prompt(prompt: str, default: str = "", max_chars: int = 256) -> str:
    """Bounded console input helper for optional interactive test-mode prompts."""
    print(prompt, end="", flush=True)
    try:
        if not getattr(sys, "stdin").isatty():
            return default
        raw = os.read(0, max_chars + 1)
    except (EOFError, OSError):
        return default
    if len(raw) > max_chars:
        raise ValueError("console input exceeds configured length limit")
    return raw.decode("utf-8", errors="replace").strip()


@dataclass
class OriginalTable:
    header: list[str]
    rows: list[list[str]]


@dataclass
class Options:
    # 窗口分选参数 - 适度放松以提高泛化性
    n_windows: int = 20
    overlap: float = 0.30
    max_cell: int = 3000

    # 分选容差参数 - 适度放松
    doa_tol: float = 0.8
    cf_tol: float = 0.18
    pw_tol: float = 0.35

    # 合并参数 - 适度放松
    merge_doa: float = 1.2
    merge_pri: float = 0.15
    merge_pri_loose: float = 0.55
    merge_cf: float = 0.15
    merge_cf_loose: float = 0.60
    merge_pw: float = 0.30
    merge_pw_loose: float = 0.50

    # 脉冲数量阈值 - 适度降低
    min_global_pulses: int = 100
    min_piece_pulses: int = 20

    # 输出控制
    show_connect_output: bool = False
    plot_results: bool = True
    plot_visible: bool = False
    plot_folder: str = ""

    # 雷达识别参数
    recognize_radar: bool = True
    database_file: str = ""
    auto_add_database: bool = False
    interactive_database: bool = False
    recognition_tolerance: float = 0.15
    recognition_min_cluster_ratio: float = 0.10
    recognition_min_pts: int = 4
    recognition_model_prefix: str = "Radar"
    write_radar_toa_file: bool = True
    recognition_eps_pri: float = 2
    recognition_eps_rf: float = 2
    recognition_eps_doa: float = 2
    recognition_eps_pw: float = 3
    recognition_eps_pa: float = 3


@dataclass
class Piece:
    idx: np.ndarray
    cf: float
    doa: float
    pw: float
    pa: float
    pri: float
    n: int
    toa_span: tuple[float, float]
    window: int = 0
    channel: int = 0
    subcell: int = 0


@dataclass
class Group:
    members: list[int]
    idx: np.ndarray
    cf: float
    doa: float
    pw: float
    pa: float
    pri: float
    n: int
    toa_span: tuple[float, float]


@dataclass
class Feature:
    CF: float
    DOA: float
    PW: float
    PA: float
    PRI: float
    PulseCount: int
    TOAStart_us: float
    TOAEnd_us: float
    FragmentCount: int


def ceshi_with_recognition(data_file: str | Path | None = None, *varargin: Any) -> tuple[
    np.ndarray, list[np.ndarray], list[Feature], list[Piece]
]:
    """主分选函数 - 优化版本，目标准确率95%以上"""
    main_folder = SCRIPT_DIR
    if data_file is None or str(data_file).strip() == "":
        data_file = main_folder / "PDW_receiver_30db(1).csv"
    data_file = resolve_data_file(data_file, main_folder)

    # 使用适度放松的connect参数 - 目标准确率95%以上
    default_connect_params = np.array([0.5, 2000, 0.20, 2, 3, 40, 60, 4], dtype=float)

    original_table, pdw = read_pdw_table(data_file)
    if pdw.shape[1] < 5:
        raise ValueError("CSV must contain at least 5 columns: RadarID, TOA, DOA, CF, PW.")

    toa_raw = pdw[:, 1]
    toa_scale = infer_toa_scale(toa_raw, default_connect_params)
    toa_us_unsorted = toa_raw * toa_scale
    doa_unsorted = pdw[:, 2]
    cf_unsorted = pdw[:, 3] / 1000
    pw_unsorted = pdw[:, 4]
    if pdw.shape[1] >= 6:
        pa_unsorted = pdw[:, 5]
    else:
        pa_unsorted = np.zeros_like(toa_raw)

    original_rows = np.argsort(toa_us_unsorted.reshape(-1), kind="mergesort")
    toa_us = toa_us_unsorted[original_rows]
    cf = cf_unsorted[original_rows]
    doa = doa_unsorted[original_rows]
    pw = pw_unsorted[original_rows]
    pa = pa_unsorted[original_rows]

    opt = make_balanced_options(cf, doa, pw, toa_scale)
    connect_params, opt = parse_inputs(default_connect_params, opt, *varargin)

    density_per_sec, raw_span_sec = estimate_density(toa_raw, toa_scale)
    print("\n========== 平衡优化雷达分选 (目标准确率95%以上) ==========")
    print(f"数据文件: {data_file}")
    print(f"脉冲数: {toa_us.size}")
    print(f"TOA跨度: {raw_span_sec:.9g} s, 密度: {density_per_sec:.2f} 脉冲/s")
    print(f"TOA单位: 微秒, 缩放系数={toa_scale:g}")
    print(f"connect_select_pro参数: {np.array2string(connect_params, separator=' ')}")
    print(f"窗口数={opt.n_windows}, 重叠率={opt.overlap * 100:.0f}%, max_cell={opt.max_cell}")
    print(f"容差参数: CF={opt.cf_tol:.6g}, DOA={opt.doa_tol:.6g}, PW={opt.pw_tol:.6g}")
    print(f"合并参数: CF={opt.merge_cf:.6g}, DOA={opt.merge_doa:.6g}, PW={opt.merge_pw:.6g}, PRI={opt.merge_pri:.6g}")
    print(f"最小脉冲数: 全局={opt.min_global_pulses}, 片段={opt.min_piece_pulses}")
    print("==================================================\n")

    pieces = collect_window_pieces(toa_us, cf, doa, pw, pa, connect_params, opt)
    print(f"\n窗口分选生成 {len(pieces)} 个候选片段")

    groups = merge_pieces_greedy(pieces, toa_us, cf, doa, pw, pa, opt)
    print(f"片段合并生成 {len(groups)} 个候选组")

    labels_sorted, _, _, _ = assign_final_labels(
        groups, pieces, toa_us, cf, doa, pw, pa, original_rows, opt
    )
    labels_sorted, final_groups, final_features = refine_final_label_merge(
        labels_sorted, toa_us, cf, doa, pw, pa, original_rows, opt
    )
    piece_to_final = map_pieces_to_final_labels(pieces, labels_sorted)

    new_labels = np.zeros(labels_sorted.size, dtype=int)
    new_labels[original_rows] = labels_sorted

    base_output = output_base_name(data_file)
    label_file = Path(f"{base_output}_balanced_with_labels.csv")
    sig_file = Path(f"{base_output}_balanced_signatures.csv")
    frag_file = Path(f"{base_output}_balanced_fragments.csv")
    acc_file = Path(f"{base_output}_balanced_accuracy.csv")
    recog_file = Path(f"{base_output}_balanced_recognition.csv")
    plot_folder = Path(opt.plot_folder) if opt.plot_folder else Path(f"{base_output}_balanced_plots")
    db_file = Path(opt.database_file) if opt.database_file else data_file.parent / "radar_database.mat"

    radar_models: list[str] = []
    if opt.recognize_radar:
        radar_models, _, _ = recognize_and_update_database(
            labels_sorted, toa_us, toa_raw, original_rows, cf, doa, pw, pa, db_file, recog_file, opt
        )

    write_label_file(original_table, new_labels, label_file, radar_models)
    write_signature_file(final_features, sig_file)
    write_fragment_file(pieces, piece_to_final, frag_file)
    accuracy_stats = write_accuracy_report(pdw[:, 0], new_labels, acc_file)
    if opt.plot_results:
        plot_radar_figures(labels_sorted, toa_us, cf, pw, pa, plot_folder, opt)

    classified = int(np.sum(new_labels > 0))
    print("\n========== 最终结果 ==========")
    print(f"识别雷达数: {len(final_features)}")
    print(f"分类脉冲: {classified}/{new_labels.size} ({100 * classified / max(new_labels.size, 1):.2f}%)")
    print(f"标签文件: {label_file}")
    print(f"特征文件: {sig_file}")
    print(f"片段文件: {frag_file}")
    print(f"准确率文件: {acc_file}")
    if opt.recognize_radar:
        print(f"雷达数据库: {db_file}")
    if opt.plot_results:
        print(f"绘图文件夹: {plot_folder}")
    if accuracy_stats:
        print(
            "正确脉冲: "
            f"{accuracy_stats['CorrectPulses']}/{accuracy_stats['TotalPulses']} "
            f"(总体准确率 {accuracy_stats['OverallAccuracy'] * 100:.2f}%)"
        )
        print(
            f"分类准确率: {accuracy_stats['ClassifiedAccuracy'] * 100:.2f}%, "
            f"遗漏脉冲: {accuracy_stats['MissedPulses']}"
        )
        print(f"平均分选准确率: {accuracy_stats['AverageSortAccuracy'] * 100:.2f}%")
    print_feature_summary(final_features)
    print("==================================")

    return new_labels, final_groups, final_features, pieces


def make_options(cf: np.ndarray, doa: np.ndarray, pw: np.ndarray, toa_scale: float) -> Options:
    return make_balanced_options(cf, doa, pw, toa_scale)


def make_balanced_options(cf: np.ndarray, doa: np.ndarray, pw: np.ndarray, toa_scale: float) -> Options:
    """
    创建平衡的Options对象 - 目标准确率95%以上
    通过适度放松参数来降低过拟合，提高泛化能力
    """
    opt = Options()

    # 根据数据特征自适应调整
    cf_valid = np.abs(cf[np.isfinite(cf)])
    pw_valid = np.abs(pw[np.isfinite(pw)])
    cf_med = float(np.median(cf_valid)) if cf_valid.size else 0.0
    pw_med = float(np.median(pw_valid)) if pw_valid.size else 0.0

    if not math.isfinite(cf_med):
        cf_med = 0.0
    if not math.isfinite(pw_med):
        pw_med = 0.0

    # CF参数 - 适度放松
    if cf_med < 100:
        opt.cf_tol = 0.18
        opt.merge_cf = 0.15
        opt.merge_cf_loose = 0.60
    else:
        opt.cf_tol = 80
        opt.merge_cf = 15
        opt.merge_cf_loose = 120

    # PW参数 - 适度放松
    if pw_med < 20 or toa_scale == 1e6:
        opt.pw_tol = 0.35
        opt.merge_pw = 0.30
        opt.merge_pw_loose = 0.50
    else:
        opt.pw_tol = 70
        opt.merge_pw = 10
        opt.merge_pw_loose = 25

    # DOA参数 - 适度放松
    opt.doa_tol = 0.8
    opt.merge_doa = 1.2

    # PRI参数 - 适度放松
    opt.merge_pri = 0.15
    opt.merge_pri_loose = 0.55

    # 窗口和阈值 - 适度调整
    opt.n_windows = 20
    opt.overlap = 0.30
    opt.max_cell = 3000
    opt.min_global_pulses = 100
    opt.min_piece_pulses = 20

    # 雷达识别 - 适度放松
    opt.recognize_radar = True
    opt.recognition_tolerance = 0.15
    opt.recognition_min_cluster_ratio = 0.10
    opt.recognition_min_pts = 4

    return opt


def resolve_data_file(data_file: str | Path, main_folder: Path) -> Path:
    text = str(data_file).strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        text = text[1:-1]
    path = Path(text)
    candidates = [path, Path.cwd() / path]
    if main_folder:
        candidates.append(main_folder / path)
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError(f"Cannot find data file: {data_file}")


def read_pdw_table(data_file: Path) -> tuple[OriginalTable, np.ndarray]:
    rows = _read_csv_rows(data_file)
    if not rows:
        raise ValueError("CSV is empty.")

    first = rows[0]
    first_ncols = min(6, len(first))
    has_header = not _looks_numeric_row(first[:first_ncols])

    if has_header:
        header = [str(cell) for cell in first]
        data_rows = rows[1:]
        table_rows = [list(row) for row in data_rows]
        ncols = min(6, len(header))
    else:
        max_cols = max(len(row) for row in rows)
        ncols = min(6, max_cols)
        header = DEFAULT_COLUMN_NAMES[:ncols]
        data_rows = rows
        table_rows = [[_format_csv_number(_to_float(row[i]) if i < len(row) else np.nan) for i in range(ncols)] for row
                      in rows]

    if ncols == 0:
        raise ValueError("CSV must contain numeric columns.")

    pdw = np.empty((len(data_rows), ncols), dtype=float)
    for r, row in enumerate(data_rows):
        for c in range(ncols):
            value = row[c] if c < len(row) else ""
            pdw[r, c] = _to_float(value)
    return OriginalTable(header, table_rows), pdw.astype(float)


def _read_csv_rows(path: Path) -> list[list[str]]:
    last_error: Exception | None = None
    for encoding in ("utf-8-sig", "gbk", "latin1"):
        try:
            with path.open("r", encoding=encoding, newline="") as f:
                return [row for row in csv.reader(f) if row]
        except UnicodeDecodeError as exc:
            last_error = exc
    if last_error is not None:
        raise last_error
    return []


def _looks_numeric_row(row: Sequence[str]) -> bool:
    if not row:
        return False
    try:
        for value in row:
            _to_float(value)
    except ValueError:
        return False
    return True


def _to_float(value: Any) -> float:
    text = str(value).strip()
    if text == "":
        return float("nan")
    try:
        return float(text)
    except ValueError as exc:
        raise ValueError("The first six CSV columns must be numeric.") from exc


def _format_csv_number(value: float) -> str:
    if not math.isfinite(value):
        return ""
    return f"{value:.15g}"


def parse_inputs(default_connect_params: np.ndarray, opt: Options, *varargin: Any) -> tuple[np.ndarray, Options]:
    connect_params = default_connect_params.astype(float).copy()
    args = list(varargin)
    if len(args) >= 8 and all(is_numeric_scalar_like(value) for value in args[:8]):
        for k in range(8):
            connect_params[k] = scalar_to_double(args[k])
        args = args[8:]
    if not args:
        return connect_params, opt
    if len(args) % 2 != 0:
        raise ValueError("Optional settings must be name/value pairs.")

    for key_raw, val in zip(args[0::2], args[1::2]):
        key = str(key_raw).strip().lower().lstrip("-").replace("_", "")
        if key in {"numwindows", "nwindows", "windows"}:
            opt.n_windows = max(1, matlab_round_scalar(scalar_to_double(val)))
        elif key == "overlap":
            opt.overlap = min(0.9, max(0.0, scalar_to_double(val)))
        elif key == "maxcell":
            opt.max_cell = max(200, matlab_round_scalar(scalar_to_double(val)))
        elif key == "cftol":
            opt.cf_tol = scalar_to_double(val)
        elif key == "doatol":
            opt.doa_tol = scalar_to_double(val)
        elif key == "pwtol":
            opt.pw_tol = scalar_to_double(val)
        elif key == "mergecf":
            opt.merge_cf = scalar_to_double(val)
        elif key == "mergedoa":
            opt.merge_doa = scalar_to_double(val)
        elif key == "mergepw":
            opt.merge_pw = scalar_to_double(val)
        elif key == "mergepri":
            opt.merge_pri = scalar_to_double(val)
        elif key == "mergepriloose":
            opt.merge_pri_loose = scalar_to_double(val)
        elif key == "minglobalpulses":
            opt.min_global_pulses = max(1, matlab_round_scalar(scalar_to_double(val)))
        elif key == "minpiecepulses":
            opt.min_piece_pulses = max(1, matlab_round_scalar(scalar_to_double(val)))
        elif key == "showconnectoutput":
            opt.show_connect_output = to_bool(val)
        elif key == "plotresults":
            opt.plot_results = to_bool(val)
        elif key == "plotvisible":
            opt.plot_visible = to_bool(val)
        elif key == "plotfolder":
            opt.plot_folder = str(val)
        elif key in {"recognizeradar", "recognition"}:
            opt.recognize_radar = to_bool(val)
        elif key in {"databasefile", "dbfile"}:
            opt.database_file = str(val)
        elif key in {"autoadddatabase", "autoaddtodatabase", "autoaddradar"}:
            opt.auto_add_database = to_bool(val)
        elif key in {"interactivedatabase", "interactiveadddatabase"}:
            opt.interactive_database = to_bool(val)
        elif key in {"recognitiontolerance", "matchtolerance"}:
            opt.recognition_tolerance = scalar_to_double(val)
        elif key in {"recognitionminclusterratio", "minclusterratio"}:
            opt.recognition_min_cluster_ratio = scalar_to_double(val)
        elif key in {"recognitionminpts", "minpts"}:
            opt.recognition_min_pts = max(1, matlab_round_scalar(scalar_to_double(val)))
        elif key in {"recognitionprefix", "recognitionmodelprefix", "modelprefix"}:
            opt.recognition_model_prefix = str(val)
        elif key in {"writeadtoa", "writeradartoa", "writeradartoafile"}:
            opt.write_radar_toa_file = to_bool(val)
        elif key in {"epspri", "recognitionepspri"}:
            opt.recognition_eps_pri = scalar_to_double(val)
        elif key in {"epsrf", "epscf", "recognitionepsrf", "recognitionepscf"}:
            opt.recognition_eps_rf = scalar_to_double(val)
        elif key in {"epsdoa", "recognitionepsdoa"}:
            opt.recognition_eps_doa = scalar_to_double(val)
        elif key in {"epspw", "recognitionepspw"}:
            opt.recognition_eps_pw = scalar_to_double(val)
        elif key in {"epspa", "recognitionepspa"}:
            opt.recognition_eps_pa = scalar_to_double(val)
        else:
            raise ValueError(f"Unknown option: {key_raw}")
    return connect_params, opt


def is_numeric_scalar_like(value: Any) -> bool:
    try:
        number = scalar_to_double(value)
    except ValueError:
        return False
    return math.isfinite(number)


def scalar_to_double(value: Any) -> float:
    if isinstance(value, np.ndarray):
        if value.size != 1:
            raise ValueError("Expected a finite scalar numeric value.")
        value = value.reshape(-1)[0]
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Expected a finite scalar numeric value.") from exc
    if not math.isfinite(number):
        raise ValueError("Expected a finite scalar numeric value.")
    return number


def to_bool(value: Any) -> bool:
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"false", "0", "no", "n", "off"}:
            return False
        if text in {"true", "1", "yes", "y", "on"}:
            return True
    if isinstance(value, np.ndarray):
        return bool(np.any(value))
    return bool(value)


def matlab_round_scalar(value: float) -> int:
    if value >= 0:
        return int(math.floor(value + 0.5))
    return int(math.ceil(value - 0.5))


def matlab_round_array(values: np.ndarray) -> np.ndarray:
    arr = np.asarray(values, dtype=float)
    return (np.sign(arr) * np.floor(np.abs(arr) + 0.5)).astype(int)


def infer_toa_scale(toa_raw: np.ndarray, params: np.ndarray) -> float:
    toa = toa_raw[np.isfinite(toa_raw)]
    toa_scale = 1.0
    if toa.size < 2:
        return toa_scale
    toa = np.sort(toa.reshape(-1))
    span = float(toa[-1] - toa[0])
    dt = np.diff(toa)
    dt = dt[(dt > 0) & np.isfinite(dt)]
    med_dt = span / max(toa.size - 1, 1) if dt.size == 0 else float(np.median(dt))
    if span > 0 and span <= 20 and med_dt < 0.01 and params[1] > 100:
        toa_scale = 1e6
    return toa_scale


def estimate_density(toa_raw: np.ndarray, toa_scale: float) -> tuple[float, float]:
    toa = toa_raw[np.isfinite(toa_raw)]
    if toa.size < 2:
        return 0.0, 0.0
    span_raw = float(np.max(toa) - np.min(toa))
    span_sec = span_raw if toa_scale == 1e6 else span_raw * 1e-6
    density_per_sec = toa_raw.size / max(span_sec, np.finfo(float).eps)
    return float(density_per_sec), float(span_sec)


def collect_window_pieces(
        toa: np.ndarray,
        cf: np.ndarray,
        doa: np.ndarray,
        pw: np.ndarray,
        pa: np.ndarray,
        connect_params: np.ndarray,
        opt: Options,
) -> list[Piece]:
    pieces: list[Piece] = []
    if toa.size == 0:
        return pieces

    t0 = float(np.min(toa))
    t1 = float(np.max(toa))
    window_len = (t1 - t0) / max(opt.n_windows, 1)
    if window_len <= 0:
        return pieces
    step = window_len * (1 - opt.overlap)
    if step <= 0:
        step = window_len

    win_starts = matlab_colon(t0, step, t1)
    print(f"实际窗口数: {len(win_starts)}, 窗口长度={window_len:.6g} us, 步长={step:.6g} us")
    progress_step = max(1, matlab_round_scalar(len(win_starts) / 10))
    for w, ws in enumerate(win_starts, start=1):
        we = ws + window_len
        eps_we = np.spacing(max(abs(we), 1.0))
        widx = np.flatnonzero((toa >= ws) & (toa < we + eps_we))
        if widx.size < opt.min_piece_pulses:
            continue
        win_pieces = sort_one_window(w, widx, toa, cf, doa, pw, pa, connect_params, opt)
        pieces.extend(win_pieces)
        if (w % progress_step) == 0 or w == len(win_starts):
            print(f"  窗口 {w}/{len(win_starts)}: 脉冲数={widx.size}, 总片段数={len(pieces)}")
    return pieces


def matlab_colon(start: float, step: float, stop: float) -> list[float]:
    values: list[float] = []
    current = start
    limit = stop + np.spacing(max(abs(stop), 1.0))
    while current <= limit:
        values.append(float(current))
        current += step
    return values


def sort_one_window(
        win_id: int,
        widx: np.ndarray,
        toa: np.ndarray,
        cf: np.ndarray,
        doa: np.ndarray,
        pw: np.ndarray,
        pa: np.ndarray,
        connect_params: np.ndarray,
        opt: Options,
) -> list[Piece]:
    pieces: list[Piece] = []
    cells = channelize_cells(widx, cf, doa, pw, opt)
    for ci, cidx in enumerate(cells, start=1):
        if cidx.size < opt.min_piece_pulses:
            continue
        sub_cells = split_big_cell(cidx, toa, opt.max_cell) if cidx.size > opt.max_cell else [cidx.reshape(-1)]
        for sc, sub in enumerate(sub_cells, start=1):
            if sub.size < opt.min_piece_pulses:
                continue
            order = np.argsort(toa[sub], kind="mergesort")
            sub_sorted = sub[order]
            t_sorted = toa[sub_sorted]
            lab = safe_connect_select(t_sorted, cf[sub_sorted], connect_params, opt)
            rno = int(np.max(np.concatenate(([0], lab.reshape(-1))))) if lab.size else 0
            for rr in range(1, rno + 1):
                sel = sub_sorted[lab == rr]
                if sel.size < opt.min_piece_pulses:
                    continue
                piece = make_piece(sel, toa, cf, doa, pw, pa)
                piece.window = win_id
                piece.channel = ci
                piece.subcell = sc
                pieces.append(piece)
    return pieces


def channelize_cells(widx: np.ndarray, cf: np.ndarray, doa: np.ndarray, pw: np.ndarray, opt: Options) -> list[
    np.ndarray]:
    cf_w = cf[widx]
    doa_w = doa[widx]
    pw_w = pw[widx]
    good = np.isfinite(cf_w) & np.isfinite(doa_w) & np.isfinite(pw_w)
    widx = widx[good]
    cf_w = cf_w[good]
    doa_w = doa_w[good]
    pw_w = pw_w[good]
    if widx.size == 0:
        return []
    key = np.column_stack(
        (
            matlab_round_array(cf_w / opt.cf_tol),
            matlab_round_array(doa_w / opt.doa_tol),
            matlab_round_array(pw_w / opt.pw_tol),
        )
    )
    _, inverse = np.unique(key, axis=0, return_inverse=True)
    return [widx[inverse == k] for k in range(int(np.max(inverse)) + 1)]


def split_big_cell(cidx: np.ndarray, toa: np.ndarray, max_cell: int) -> list[np.ndarray]:
    order = np.argsort(toa[cidx], kind="mergesort")
    cidx = cidx[order]
    n = cidx.size
    n_parts = int(math.ceil(n / max_cell))
    edges = matlab_round_array(np.linspace(0, n, n_parts + 1))
    return [cidx[edges[k]: edges[k + 1]] for k in range(n_parts)]


def safe_connect_select(toa: np.ndarray, cf: np.ndarray, params: np.ndarray, opt: Options) -> np.ndarray:
    pri_min, pri_max, theta, block_combine_num, con_num, pulse_num_thr, space, jit_num = params.tolist()
    try:
        if opt.show_connect_output:
            lab, _ = connect_select_pro(
                toa.reshape(-1),
                cf.reshape(-1),
                pri_min,
                pri_max,
                theta,
                int(block_combine_num),
                int(con_num),
                int(pulse_num_thr),
                space,
                int(jit_num),
            )
        else:
            sink = io.StringIO()
            with contextlib.redirect_stdout(sink):
                lab, _ = connect_select_pro(
                    toa.reshape(-1),
                    cf.reshape(-1),
                    pri_min,
                    pri_max,
                    theta,
                    int(block_combine_num),
                    int(con_num),
                    int(pulse_num_thr),
                    space,
                    int(jit_num),
                )
        return np.asarray(lab, dtype=int).reshape(-1)
    except Exception as exc:
        print(f"  connect_select_pro跳过了一个单元: {exc}")
        return np.zeros(toa.size, dtype=int)


def make_piece(sel: np.ndarray, toa: np.ndarray, cf: np.ndarray, doa: np.ndarray, pw: np.ndarray,
               pa: np.ndarray) -> Piece:
    sel = sel.reshape(-1).astype(int)
    tt = np.sort(toa[sel])
    return Piece(
        idx=sel,
        cf=nanmedian(cf[sel]),
        doa=nanmedian(doa[sel]),
        pw=nanmedian(pw[sel]),
        pa=nanmedian(pa[sel]),
        pri=fundamental_pri(tt),
        n=int(sel.size),
        toa_span=(float(np.min(tt)), float(np.max(tt))),
    )


def nanmedian(values: np.ndarray) -> float:
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    if values.size == 0:
        return float("nan")
    return float(np.median(values))


def merge_pieces_greedy(
        pieces: Sequence[Piece],
        toa: np.ndarray,
        cf: np.ndarray,
        doa: np.ndarray,
        pw: np.ndarray,
        pa: np.ndarray,
        opt: Options,
) -> list[Group]:
    groups: list[Group] = []
    if not pieces:
        return groups
    order = np.argsort([-piece.n for piece in pieces], kind="mergesort")
    for pid in order.tolist():
        piece = pieces[pid]
        best_g = -1
        best_score = math.inf
        for gi, group in enumerate(groups):
            ok, score = match_piece_to_group(piece, group, opt)
            if ok and score < best_score:
                best_g = gi
                best_score = score
        if best_g < 0:
            groups.append(new_group(pid, piece))
        else:
            groups[best_g] = add_piece_to_group(groups[best_g], pid, piece, toa, cf, doa, pw, pa)
    return consolidate_groups(groups, toa, cf, doa, pw, pa, opt)


def new_group(pid: int, piece: Piece) -> Group:
    idx = np.unique(piece.idx.reshape(-1))
    return Group(
        members=[int(pid)],
        idx=idx,
        cf=piece.cf,
        doa=piece.doa,
        pw=piece.pw,
        pa=piece.pa,
        pri=piece.pri,
        n=int(idx.size),
        toa_span=piece.toa_span,
    )


def add_piece_to_group(
        group: Group,
        pid: int,
        piece: Piece,
        toa: np.ndarray,
        cf: np.ndarray,
        doa: np.ndarray,
        pw: np.ndarray,
        pa: np.ndarray,
) -> Group:
    group.members = sorted(set(group.members).union({int(pid)}))
    group.idx = np.unique(np.concatenate((group.idx.reshape(-1), piece.idx.reshape(-1))))
    return refresh_group_signature(group, toa, cf, doa, pw, pa)


def consolidate_groups(
        groups: Sequence[Group],
        toa: np.ndarray,
        cf: np.ndarray,
        doa: np.ndarray,
        pw: np.ndarray,
        pa: np.ndarray,
        opt: Options,
) -> list[Group]:
    groups_out: list[Group] = []
    if not groups:
        return groups_out
    order = np.argsort([-group.n for group in groups], kind="mergesort")
    for group_index in order.tolist():
        candidate = groups[group_index]
        best_g = -1
        best_score = math.inf
        for gi, group in enumerate(groups_out):
            ok, score = match_piece_to_group(candidate, group, opt)
            if ok and score < best_score:
                best_g = gi
                best_score = score
        if best_g < 0:
            groups_out.append(candidate)
        else:
            groups_out[best_g].members = sorted(set(groups_out[best_g].members).union(candidate.members))
            groups_out[best_g].idx = np.unique(
                np.concatenate((groups_out[best_g].idx.reshape(-1), candidate.idx.reshape(-1)))
            )
            groups_out[best_g] = refresh_group_signature(groups_out[best_g], toa, cf, doa, pw, pa)
    return groups_out


def refresh_group_signature(
        group: Group, toa: np.ndarray, cf: np.ndarray, doa: np.ndarray, pw: np.ndarray, pa: np.ndarray
) -> Group:
    idx = group.idx.reshape(-1).astype(int)
    tt = np.sort(toa[idx])
    group.cf = nanmedian(cf[idx])
    group.doa = nanmedian(doa[idx])
    group.pw = nanmedian(pw[idx])
    group.pa = nanmedian(pa[idx])
    group.pri = fundamental_pri(tt)
    group.n = int(idx.size)
    group.toa_span = (float(np.min(tt)), float(np.max(tt)))
    return group


def match_piece_to_group(piece: Piece | Group, group: Group, opt: Options) -> tuple[bool, float]:
    if not math.isfinite(piece.doa) or not math.isfinite(group.doa):
        return False, math.inf
    doa_diff = abs(piece.doa - group.doa)
    if doa_diff > opt.merge_doa:
        return False, math.inf

    cf_diff = abs(piece.cf - group.cf)
    cf_ok = math.isfinite(cf_diff) and cf_diff <= opt.merge_cf
    cf_loose_ok = math.isfinite(cf_diff) and cf_diff <= opt.merge_cf_loose
    pw_ok = pw_close(piece.pw, group.pw, opt.merge_pw, 0.35)
    pw_loose_ok = pw_close(piece.pw, group.pw, opt.merge_pw_loose, 0.95)

    shape_ok = (cf_ok or pw_ok) and (cf_loose_ok or pw_loose_ok) and pw_loose_ok
    pri_ok = pri_harmonic_ok(piece.pri, group.pri, opt.merge_pri)
    loose_pri_ok = pw_ok and pri_relative_ok(piece.pri, group.pri, opt.merge_pri_loose)
    strong_cf_doa_pri_ok = (
            cf_ok
            and doa_diff <= 0.25
            and (pri_relative_ok(piece.pri, group.pri, 0.12) or pri_harmonic_ok(piece.pri, group.pri, opt.merge_pri))
    )

    ok = (shape_ok and (pri_ok or loose_pri_ok)) or strong_cf_doa_pri_ok
    if not ok:
        return False, math.inf

    pw_diff = abs(piece.pw - group.pw)
    doa_score = doa_diff / max(opt.merge_doa, np.finfo(float).eps)
    cf_score = min(cf_diff / max(opt.merge_cf, np.finfo(float).eps),
                   cf_diff / max(opt.merge_cf_loose, np.finfo(float).eps))
    pw_score = min(pw_diff / max(opt.merge_pw, np.finfo(float).eps),
                   pw_diff / max(opt.merge_pw_loose, np.finfo(float).eps))
    pri_score = pri_harmonic_score(piece.pri, group.pri)
    score = doa_score + 0.75 * cf_score + 0.75 * pw_score + pri_score
    return True, float(score)


def pw_close(pw1: float, pw2: float, abs_tol: float, low_pw_rel_tol: float) -> bool:
    if not math.isfinite(pw1) or not math.isfinite(pw2):
        return False
    diff = abs(pw1 - pw2)
    if diff > abs_tol:
        return False
    ref = min(abs(pw1), abs(pw2))
    if ref < 1:
        return diff / max(ref, np.finfo(float).eps) <= low_pw_rel_tol
    return True


def pri_harmonic_ok(p1: float, p2: float, rel_tol: float) -> bool:
    if p1 <= 0 or p2 <= 0 or not math.isfinite(p1) or not math.isfinite(p2):
        return False
    hi = max(p1, p2)
    lo = min(p1, p2)
    ratio = hi / lo
    k = matlab_round_scalar(ratio)
    return k >= 1 and k <= 8 and abs(ratio - k) <= rel_tol * k


def pri_relative_ok(p1: float, p2: float, rel_tol: float) -> bool:
    if p1 <= 0 or p2 <= 0 or not math.isfinite(p1) or not math.isfinite(p2):
        return False
    return abs(p1 - p2) / max(min(abs(p1), abs(p2)), np.finfo(float).eps) <= rel_tol


def pri_harmonic_score(p1: float, p2: float) -> float:
    if p1 <= 0 or p2 <= 0 or not math.isfinite(p1) or not math.isfinite(p2):
        return math.inf
    hi = max(p1, p2)
    lo = min(p1, p2)
    ratio = hi / lo
    k = max(1, matlab_round_scalar(ratio))
    return float(abs(ratio - k) / k)


def fundamental_pri(t_sorted: np.ndarray) -> float:
    d = np.diff(np.asarray(t_sorted, dtype=float).reshape(-1))
    d = d[(d > 0) & np.isfinite(d)]
    if d.size == 0:
        return 0.0
    lo = float(np.min(d))
    hi = percentile_value(d, 90)
    if not math.isfinite(hi) or hi <= lo:
        return float(np.median(d))
    edges = np.linspace(lo, hi, 51)
    hist, _ = np.histogram(d, bins=edges)
    if hist.size == 0:
        return float(np.median(d))
    k = int(np.argmax(hist))
    if k == edges.size - 2:
        in_bin = (d >= edges[k]) & (d <= edges[k + 1])
    else:
        in_bin = (d >= edges[k]) & (d < edges[k + 1])
    return float(np.median(d[in_bin])) if np.any(in_bin) else float(np.median(d))


def percentile_value(values: np.ndarray, pct: float) -> float:
    x = np.sort(np.asarray(values, dtype=float).reshape(-1))
    if x.size == 0:
        return float("nan")
    pos = 1 + (x.size - 1) * pct / 100
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return float(x[lo - 1])
    return float(x[lo - 1] + (x[hi - 1] - x[lo - 1]) * (pos - lo))


def assign_final_labels(
        groups: Sequence[Group],
        pieces: Sequence[Piece],
        toa: np.ndarray,
        cf: np.ndarray,
        doa: np.ndarray,
        pw: np.ndarray,
        pa: np.ndarray,
        original_rows: np.ndarray,
        opt: Options,
) -> tuple[np.ndarray, list[np.ndarray], list[Feature], np.ndarray]:
    labels_sorted = np.zeros(toa.size, dtype=int)
    final_groups: list[np.ndarray] = []
    final_features: list[Feature] = []
    piece_to_final = np.zeros(len(pieces), dtype=int)
    if not groups:
        return labels_sorted, final_groups, final_features, piece_to_final

    order = np.argsort([-group.n for group in groups], kind="mergesort")
    radar_no = 0
    for group_index in order.tolist():
        group = groups[group_index]
        idx = np.unique(group.idx.reshape(-1))
        new_idx = idx[labels_sorted[idx] == 0]
        if new_idx.size < opt.min_global_pulses:
            continue
        radar_no += 1
        labels_sorted[new_idx] = radar_no
        final_groups.append(original_rows[new_idx] + 1)
        final_features.append(build_feature(new_idx, toa, cf, doa, pw, pa, len(group.members)))
        for member in group.members:
            piece_to_final[member] = radar_no
    return labels_sorted, final_groups, final_features, piece_to_final


def build_feature(
        idx: np.ndarray,
        toa: np.ndarray,
        cf: np.ndarray,
        doa: np.ndarray,
        pw: np.ndarray,
        pa: np.ndarray,
        fragment_count: int,
) -> Feature:
    idx = idx.reshape(-1).astype(int)
    tt = np.sort(toa[idx])
    return Feature(
        CF=nanmedian(cf[idx]),
        DOA=nanmedian(doa[idx]),
        PW=nanmedian(pw[idx]),
        PA=nanmedian(pa[idx]),
        PRI=fundamental_pri(tt),
        PulseCount=int(idx.size),
        TOAStart_us=float(np.min(tt)),
        TOAEnd_us=float(np.max(tt)),
        FragmentCount=int(fragment_count),
    )


def refine_final_label_merge(
        labels_in: np.ndarray,
        toa: np.ndarray,
        cf: np.ndarray,
        doa: np.ndarray,
        pw: np.ndarray,
        pa: np.ndarray,
        original_rows: np.ndarray,
        opt: Options,
) -> tuple[np.ndarray, list[np.ndarray], list[Feature]]:
    labels_out = np.zeros_like(labels_in, dtype=int)
    final_groups: list[np.ndarray] = []
    final_features: list[Feature] = []
    old_labels = np.unique(labels_in[labels_in > 0])
    if old_labels.size == 0:
        return labels_out, final_groups, final_features

    candidates: list[Group] = []
    for k, old_label in enumerate(old_labels.tolist(), start=1):
        idx = np.flatnonzero(labels_in == old_label)
        piece = label_candidate(idx, toa, cf, doa, pw, pa)
        candidates.append(new_group(k, piece))

    merged = consolidate_groups(candidates, toa, cf, doa, pw, pa, opt)
    if not merged:
        return labels_out, final_groups, final_features

    order = np.argsort([-group.n for group in merged], kind="mergesort")
    radar_no = 0
    for group_index in order.tolist():
        group = merged[group_index]
        idx = np.unique(group.idx.reshape(-1))
        if idx.size < opt.min_global_pulses:
            continue
        radar_no += 1
        labels_out[idx] = radar_no
        final_groups.append(original_rows[idx] + 1)
        final_features.append(build_feature(idx, toa, cf, doa, pw, pa, len(group.members)))
    return labels_out, final_groups, final_features


def label_candidate(idx: np.ndarray, toa: np.ndarray, cf: np.ndarray, doa: np.ndarray, pw: np.ndarray,
                    pa: np.ndarray) -> Piece:
    idx = idx.reshape(-1).astype(int)
    tt = np.sort(toa[idx])
    return Piece(
        idx=idx,
        cf=nanmedian(cf[idx]),
        doa=nanmedian(doa[idx]),
        pw=nanmedian(pw[idx]),
        pa=nanmedian(pa[idx]),
        pri=fundamental_pri(tt),
        n=int(idx.size),
        toa_span=(float(np.min(tt)), float(np.max(tt))),
    )


def map_pieces_to_final_labels(pieces: Sequence[Piece], labels_sorted: np.ndarray) -> np.ndarray:
    piece_to_final = np.zeros(len(pieces), dtype=int)
    for k, piece in enumerate(pieces):
        vals = labels_sorted[piece.idx]
        vals = vals[vals > 0]
        if vals.size == 0:
            continue
        labels, counts = np.unique(vals, return_counts=True)
        piece_to_final[k] = int(labels[int(np.argmax(counts))])
    return piece_to_final


def output_base_name(data_file: Path) -> str:
    return str(data_file.with_suffix(""))


def write_label_file(table: OriginalTable, labels: np.ndarray, output_file: Path, radar_models: Sequence[str]) -> None:
    header = list(table.header)
    rows = [list(row) for row in table.rows]
    sort_idx = ensure_column(header, "SortLabel")
    model_idx = ensure_column(header, "RadarModel") if radar_models else -1
    model_names = labels_to_model_names(labels, radar_models) if radar_models else []

    for i, row in enumerate(rows):
        while len(row) < len(header):
            row.append("")
        row[sort_idx] = str(int(labels[i])) if i < labels.size else "0"
        if radar_models:
            row[model_idx] = model_names[i] if i < len(model_names) else "Unclassified"

    with output_file.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def ensure_column(header: list[str], name: str) -> int:
    for idx, item in enumerate(header):
        if item == name:
            return idx
    header.append(name)
    return len(header) - 1


def labels_to_model_names(labels: np.ndarray, radar_models: Sequence[str]) -> list[str]:
    names: list[str] = []
    for label in labels.reshape(-1):
        label_int = int(label)
        if label_int <= 0:
            names.append("Unclassified")
        elif label_int <= len(radar_models) and radar_models[label_int - 1]:
            names.append(str(radar_models[label_int - 1]))
        else:
            names.append(f"Radar_{label_int}")
    return names


def write_signature_file(features: Sequence[Feature], output_file: Path) -> None:
    names = ["RadarNo", "CF", "DOA", "PW", "PA", "PRI", "PulseCount", "TOAStart_us", "TOAEnd_us", "FragmentCount"]
    rows = []
    for radar_no, feature in enumerate(features, start=1):
        rows.append(
            [
                radar_no,
                feature.CF,
                feature.DOA,
                feature.PW,
                feature.PA,
                feature.PRI,
                feature.PulseCount,
                feature.TOAStart_us,
                feature.TOAEnd_us,
                feature.FragmentCount,
            ]
        )
    write_rows(output_file, names, rows)


def write_fragment_file(pieces: Sequence[Piece], piece_to_final: np.ndarray, output_file: Path) -> None:
    names = [
        "FragmentNo",
        "FinalRadarNo",
        "WindowNo",
        "ChannelNo",
        "SubcellNo",
        "CF",
        "DOA",
        "PW",
        "PA",
        "PRI",
        "PulseCount",
        "TOAStart_us",
        "TOAEnd_us",
    ]
    rows = []
    for fragment_no, piece in enumerate(pieces, start=1):
        rows.append(
            [
                fragment_no,
                int(piece_to_final[fragment_no - 1]) if fragment_no - 1 < piece_to_final.size else 0,
                piece.window,
                piece.channel,
                piece.subcell,
                piece.cf,
                piece.doa,
                piece.pw,
                piece.pa,
                piece.pri,
                piece.n,
                piece.toa_span[0],
                piece.toa_span[1],
            ]
        )
    write_rows(output_file, names, rows)


def write_rows(output_file: Path, header: Sequence[str], rows: Sequence[Sequence[Any]]) -> None:
    with output_file.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def plot_radar_figures(
        labels_sorted: np.ndarray,
        toa: np.ndarray,
        cf: np.ndarray,
        pw: np.ndarray,
        pa: np.ndarray,
        plot_folder: Path,
        opt: Options,
) -> None:
    if labels_sorted.size == 0 or int(np.max(labels_sorted)) < 1:
        print("No radar labels available for plotting.")
        return
    plot_folder.mkdir(parents=True, exist_ok=True)
    try:
        import matplotlib.pyplot as plt
    except Exception as exc:
        print(f"Plotting skipped because matplotlib is unavailable: {exc}")
        return

    if not opt.plot_visible:
        plt.ioff()
    radar_ids = np.unique(labels_sorted[labels_sorted > 0])
    print(f"Saving radar TOA-parameter plots to: {plot_folder}")
    for radar_id in radar_ids.tolist():
        idx = np.flatnonzero(labels_sorted == radar_id)
        if idx.size == 0:
            continue
        order = np.argsort(toa[idx], kind="mergesort")
        idx = idx[order]
        toa_r = toa[idx]
        cf_r = cf[idx]
        pw_r = pw[idx]
        pa_r = pa[idx]

        fig, axes = plt.subplots(2, 2, figsize=(12, 8.5), facecolor="white")
        ax = axes[0, 0]
        if toa_r.size > 1:
            pri = np.diff(toa_r)
            pri_toa = toa_r[1:]
            valid = np.isfinite(pri) & (pri > 0)
            ax.plot(pri_toa[valid], pri[valid], ".", markersize=4)
        ax.grid(True)
        ax.set_xlabel("TOA (us)")
        ax.set_ylabel("PRI (us)")
        ax.set_title("TOA-PRI")

        ax = axes[0, 1]
        ax.plot(toa_r, cf_r, ".", markersize=4)
        ax.grid(True)
        ax.set_xlabel("TOA (us)")
        ax.set_ylabel("RF/CF")
        ax.set_title("TOA-RF/CF")

        ax = axes[1, 0]
        ax.plot(toa_r, pw_r, ".", markersize=4)
        ax.grid(True)
        ax.set_xlabel("TOA (us)")
        ax.set_ylabel("PW")
        ax.set_title("TOA-PW")

        ax = axes[1, 1]
        ax.plot(toa_r, pa_r, ".", markersize=4)
        ax.grid(True)
        ax.set_xlabel("TOA (us)")
        ax.set_ylabel("PA")
        ax.set_title("TOA-PA")

        fig.suptitle(f"Radar {radar_id}, pulses {idx.size}", fontweight="bold")
        fig.tight_layout()
        png_file = plot_folder / f"Radar_{int(radar_id):03d}_TOA_PRI_RF_PW_PA.png"
        fig.savefig(png_file, dpi=150)
        if not opt.plot_visible:
            plt.close(fig)
    if opt.plot_visible:
        plt.show()


def print_feature_summary(features: Sequence[Feature]) -> None:
    if not features:
        print("No final radar groups were produced.")
        return
    print(f"\n{'Radar':<8} {'CF':<10} {'DOA':<10} {'PW':<10} {'PA':<10} {'PRI_us':<10} {'Pulses':<12} {'Frags':<8}")
    print("-" * 86)
    for k, feature in enumerate(features, start=1):
        print(
            f"{k:<8d} {feature.CF:<10.4g} {feature.DOA:<10.4g} {feature.PW:<10.4g} "
            f"{feature.PA:<10.4g} {feature.PRI:<10.4g} {feature.PulseCount:<12d} {feature.FragmentCount:<8d}"
        )


def recognize_and_update_database(
        labels_sorted: np.ndarray,
        toa_us: np.ndarray,
        toa_raw: np.ndarray,
        original_rows: np.ndarray,
        cf: np.ndarray,
        doa: np.ndarray,
        pw: np.ndarray,
        pa: np.ndarray,
        db_file: Path,
        recog_file: Path,
        opt: Options,
) -> tuple[list[str], list[dict[str, Any]], list[dict[str, Any]]]:
    del toa_raw, original_rows, recog_file
    radar_count = int(np.max(np.concatenate(([0], labels_sorted.reshape(-1)))))
    radar_models = [""] * radar_count
    summary: list[dict[str, Any]] = []
    radar_db = load_radar_database(db_file)

    print("\n========== 雷达识别 ==========")
    for radar_no in range(1, radar_count + 1):
        idx = np.flatnonzero(labels_sorted == radar_no)
        if idx.size == 0:
            continue
        order = np.argsort(toa_us[idx], kind="mergesort")
        idx = idx[order]
        toa_r = toa_us[idx]
        valid_params = extract_valid_parameters(
            toa_r,
            cf[idx],
            doa[idx],
            pw[idx],
            pa[idx],
            MinClusterSizeRatio=opt.recognition_min_cluster_ratio,
            EpsPRI=opt.recognition_eps_pri,
            EpsRF=opt.recognition_eps_rf,
            EpsDOA=opt.recognition_eps_doa,
            EpsPW=opt.recognition_eps_pw,
            EpsPA=opt.recognition_eps_pa,
            MinPts=opt.recognition_min_pts,
        )

        matched_id, _, match_details = match_radar_with_database_detailed(
            valid_params, radar_db, opt.recognition_tolerance
        )
        if matched_id > 0:
            model_name = safe_database_model_name(radar_db[matched_id - 1], radar_no, opt)
            print(f"Radar {radar_no} 匹配模型: {model_name}")
        else:
            model_name = "Unknown"
            print(f"\nRadar {radar_no} 未匹配到现有数据库模型")
            display_match_details(match_details)
            print_valid_parameter_summary(valid_params)
            if opt.plot_results or opt.plot_visible:
                show_radar_parameter_figures(radar_no, toa_r, cf[idx], doa[idx], pw[idx], pa[idx], valid_params)
            if opt.interactive_database or opt.auto_add_database:
                add_to_db = _console_prompt("是否将此雷达加入数据库? (y/n): ", default="n", max_chars=8)
                if add_to_db.strip().lower() == "y":
                    new_radar = input_radar_parameters_dialog(radar_no, valid_params, opt)
                    if new_radar:
                        radar_db = add_radar_to_database(radar_db, new_radar, db_file)
                        model_name = str(new_radar["model_name"])
                        print(f"Radar {radar_no} 已保存为模型: {model_name}")
        radar_models[radar_no - 1] = model_name
    print("=======================================")
    return radar_models, summary, radar_db


def print_valid_parameter_summary(valid_params: dict[str, Any]) -> None:
    print("检测到的有效参数:")
    print_parameter_summary(valid_params, "PRI", " us")
    print_parameter_summary(valid_params, "RF", " MHz")
    print_parameter_summary(valid_params, "DOA", " deg")
    print_parameter_summary(valid_params, "PW", " us")
    print_parameter_summary(valid_params, "PA", " dBm")


def print_parameter_summary(valid_params: dict[str, Any], param_name: str, unit: str = "") -> None:
    param_data = np.asarray(valid_params.get(param_name, np.empty((0, 4))), dtype=float)
    if param_data.size == 0:
        print(f"  {param_name}: 无")
        return
    if param_data.ndim == 1:
        param_data = param_data.reshape(1, -1)
    parts = [f"{row[2]:.6g}+/-{row[3]:.6g}{unit}" for row in param_data]
    print(f"  {param_name}: {', '.join(parts)}")


def show_radar_parameter_figures(
        radar_no: int,
        toa: np.ndarray,
        rf: np.ndarray,
        doa: np.ndarray,
        pw: np.ndarray,
        pa: np.ndarray,
        valid_params: dict[str, Any],
) -> None:
    try:
        import matplotlib.pyplot as plt
    except Exception as exc:
        print(f"Interactive parameter figures skipped because matplotlib is unavailable: {exc}")
        return

    colors = ["r", "g", "m", "c", "y", "k"]
    if toa.size > 1:
        fig, ax = plt.subplots(facecolor="white")
        pri = np.diff(toa)
        pri = pri[(pri > 0) & (pri < 1e6)]
        ax.scatter(toa[1: pri.size + 1], pri, c="b", s=8, label="Original PRI")
        ax.set_xlabel("TOA (us)")
        ax.set_ylabel("PRI (us)")
        ax.set_title(f"Radar sorting result - Radar {radar_no}")
        pri_params = np.asarray(valid_params.get("PRI", np.empty((0, 4))), dtype=float)
        if pri_params.size:
            if pri_params.ndim == 1:
                pri_params = pri_params.reshape(1, -1)
            for k, row in enumerate(pri_params):
                color = colors[k % len(colors)]
                ax.axhline(row[2], color=color, linestyle="-", linewidth=2, label=f"PRI{k + 1}: {row[2]:.3f} us")
                ax.axhline(row[2] + row[3], color=color, linestyle="--")
                ax.axhline(row[2] - row[3], color=color, linestyle="--")
        ax.legend(loc="best")
        ax.grid(True)

    fig2, axes = plt.subplots(2, 2, facecolor="white")
    plot_parameter_histogram(axes[0, 0], rf, valid_params.get("RF"), "RF (MHz)", "RF distribution", "RF", "MHz", colors)
    plot_parameter_histogram(axes[0, 1], doa, valid_params.get("DOA"), "DOA (deg)", "DOA distribution", "DOA", "deg",
                             colors)
    plot_parameter_histogram(axes[1, 0], pw, valid_params.get("PW"), "PW (us)", "PW distribution", "PW", "us", colors)
    plot_parameter_histogram(axes[1, 1], pa, valid_params.get("PA"), "PA (dBm)", "PA distribution", "PA", "dBm", colors)
    fig2.suptitle(f"Radar {radar_no} parameter distribution and valid values", fontweight="bold")
    fig2.tight_layout()
    plt.show(block=True)


def plot_parameter_histogram(
        ax: Any,
        data: np.ndarray,
        param_data: Any,
        xlabel_text: str,
        title_text: str,
        param_name: str,
        unit: str,
        colors: Sequence[str],
) -> None:
    clean = data[np.isfinite(data)]
    if clean.size == 0:
        ax.hist([0], bins=1, alpha=0.7)
    else:
        ax.hist(clean, bins=50, alpha=0.7)
    ax.set_xlabel(xlabel_text)
    ax.set_ylabel("Count")
    ax.set_title(title_text)
    params = np.asarray(param_data if param_data is not None else np.empty((0, 4)), dtype=float)
    if params.size:
        if params.ndim == 1:
            params = params.reshape(1, -1)
        for k, row in enumerate(params):
            color = colors[k % len(colors)]
            ax.axvline(row[2], color=color, linestyle="-", linewidth=2,
                       label=f"{param_name}{k + 1}: {row[2]:.3f} {unit}")
        ax.legend(loc="best")
    ax.grid(True)


def load_radar_database(db_file: Path) -> list[dict[str, Any]]:
    if not db_file.is_file():
        print(f"创建新的雷达数据库: {db_file}")
        return []
    scipy_io = get_scipy_io()
    if scipy_io is None:
        json_file = db_file.with_suffix(".json")
        if json_file.is_file():
            try:
                import json

                with json_file.open("r", encoding="utf-8") as f:
                    data = json.load(f)
                radar_db = normalize_radar_database(data)
                print(f"加载雷达数据库，共 {len(radar_db)} 个模型")
                return radar_db
            except Exception as exc:
                print(f"无法读取JSON雷达数据库 ({exc})；创建新数据库")
        print("无法读取MAT雷达数据库 (scipy不可用)；创建新数据库")
        return []
    try:
        loaded = scipy_io.loadmat(str(db_file), squeeze_me=True, struct_as_record=False)
        if "radar_db" in loaded:
            radar_db = normalize_radar_database(parse_mat_radar_db(loaded["radar_db"]))
            print(f"加载雷达数据库，共 {len(radar_db)} 个模型")
            return radar_db
        print("数据库文件中没有radar_db变量；创建新数据库")
        return []
    except Exception as exc:
        print(f"无法读取雷达数据库 ({exc})；创建新数据库")
        return []


def get_scipy_io() -> Any | None:
    try:
        import scipy.io as scipy_io  # type: ignore
        return scipy_io
    except Exception:
        return None


def parse_mat_radar_db(obj: Any) -> list[dict[str, Any]]:
    if obj is None:
        return []
    entries = list(obj.reshape(-1)) if isinstance(obj, np.ndarray) else [obj]
    result: list[dict[str, Any]] = []
    for entry in entries:
        normalized = normalize_radar_entry(mat_entry_to_dict(entry))
        if normalized["model_name"] or any(normalized[field] for field in DB_FIELDS.values()):
            result.append(normalized)
    return result


def mat_entry_to_dict(entry: Any) -> dict[str, Any]:
    if isinstance(entry, dict):
        return entry
    if hasattr(entry, "_fieldnames"):
        return {field: mat_value_to_python(getattr(entry, field)) for field in entry._fieldnames}
    if isinstance(entry, np.void) and entry.dtype.names:
        return {field: mat_value_to_python(entry[field]) for field in entry.dtype.names}
    return {}


def mat_value_to_python(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        if value.dtype.kind in {"U", "S"}:
            return "".join(value.astype(str).reshape(-1).tolist())
        if value.size == 1:
            return mat_value_to_python(value.reshape(-1)[0])
        return [mat_value_to_python(item) for item in value.reshape(-1)]
    if hasattr(value, "_fieldnames"):
        return mat_entry_to_dict(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="ignore")
    if isinstance(value, np.generic):
        return value.item()
    return value


def normalize_radar_database(radar_db: Any) -> list[dict[str, Any]]:
    if radar_db is None:
        return []
    if isinstance(radar_db, dict):
        entries = [radar_db]
    elif isinstance(radar_db, np.ndarray):
        entries = [mat_entry_to_dict(item) for item in radar_db.reshape(-1)]
    elif isinstance(radar_db, Iterable) and not isinstance(radar_db, (str, bytes)):
        entries = list(radar_db)
    else:
        return []
    return [normalize_radar_entry(entry if isinstance(entry, dict) else mat_entry_to_dict(entry)) for entry in entries]


def normalize_radar_entry(entry: dict[str, Any]) -> dict[str, Any]:
    radar_id_values = to_float_list(entry.get("radar_id", []))
    return {
        "model_name": to_text(entry.get("model_name", "")),
        "pri_value": to_float_list(entry.get("pri_value", [])),
        "rf_value": to_float_list(entry.get("rf_value", [])),
        "pw_value": to_float_list(entry.get("pw_value", [])),
        "doa_value": to_float_list(entry.get("doa_value", [])),
        "pa_value": to_float_list(entry.get("pa_value", [])),
        "create_time": to_text(entry.get("create_time", "")),
        "radar_id": int(radar_id_values[0]) if radar_id_values else 0,
    }


def to_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="ignore")
    if isinstance(value, np.ndarray):
        if value.dtype.kind in {"U", "S"}:
            return "".join(value.astype(str).reshape(-1).tolist())
        if value.size == 1:
            return to_text(value.reshape(-1)[0])
    if isinstance(value, list):
        return "".join(str(item) for item in value)
    if value is None:
        return ""
    return str(value)


def to_float_list(value: Any) -> list[float]:
    if value is None:
        return []
    if isinstance(value, np.ndarray):
        return to_float_list(value.reshape(-1).tolist())
    if isinstance(value, (list, tuple)):
        output: list[float] = []
        for item in value:
            output.extend(to_float_list(item))
        return output
    if isinstance(value, str):
        return parse_input_values(value)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return []
    if not math.isfinite(number):
        return []
    return [number]


def save_radar_database(radar_db: Sequence[dict[str, Any]], db_file: Path) -> Path:
    db_file.parent.mkdir(parents=True, exist_ok=True)
    scipy_io = get_scipy_io()
    normalized_db = [normalize_radar_entry(entry) for entry in radar_db]
    if scipy_io is not None:
        dtype = [
            ("model_name", "O"),
            ("pri_value", "O"),
            ("rf_value", "O"),
            ("pw_value", "O"),
            ("doa_value", "O"),
            ("pa_value", "O"),
            ("create_time", "O"),
            ("radar_id", "O"),
        ]
        arr = np.empty((1, len(normalized_db)), dtype=dtype)
        for idx, entry in enumerate(normalized_db):
            for field, _ in dtype:
                value: Any = entry[field]
                if field.endswith("_value"):
                    value = np.asarray(value, dtype=float)
                arr[field][0, idx] = value
        scipy_io.savemat(str(db_file), {"radar_db": arr})
        return db_file

    import json

    json_file = db_file.with_suffix(".json")
    with json_file.open("w", encoding="utf-8") as f:
        json.dump(normalized_db, f, ensure_ascii=False, indent=2)
    print(f"警告: scipy未安装；数据库已保存为JSON: {json_file}")
    return json_file


def extract_valid_parameters(
        toa: np.ndarray,
        rf: np.ndarray,
        doa: np.ndarray,
        pw: np.ndarray,
        pa: np.ndarray,
        **kwargs: Any,
) -> dict[str, Any]:
    min_ratio = float(kwargs.get("MinClusterSizeRatio", 0.10))
    eps_pri = float(kwargs.get("EpsPRI", 2))
    eps_rf = float(kwargs.get("EpsRF", 2))
    eps_doa = float(kwargs.get("EpsDOA", 0.1))
    eps_pw = float(kwargs.get("EpsPW", 3))
    eps_pa = float(kwargs.get("EpsPA", 3))
    min_pts = int(kwargs.get("MinPts", 4))

    toa_sorted = np.sort(np.asarray(toa, dtype=float).reshape(-1))
    pri = np.diff(toa_sorted)
    pri = pri[(pri > 0) & np.isfinite(pri)]
    return {
        "TOA": toa_sorted,
        "N": toa_sorted.size,
        "PRI": extract_single_parameter(pri, "PRI", eps_pri, min_pts, min_ratio, 0.12),
        "RF": extract_single_parameter(rf, "RF", eps_rf, min_pts, min_ratio, 0.15),
        "DOA": extract_single_parameter(doa, "DOA", eps_doa, min_pts, min_ratio, 0.2),
        "PW": extract_single_parameter(pw, "PW", eps_pw, min_pts, min_ratio, 0.1),
        "PA": extract_single_parameter(pa, "PA", eps_pa, min_pts, min_ratio, 0.2),
    }


def extract_single_parameter(
        data: np.ndarray,
        param_name: str,
        eps_val: float,
        min_pts: int,
        min_ratio: float,
        min_class_ratio: float | None = None,
) -> np.ndarray:
    if min_class_ratio is None:
        min_class_ratio = min_ratio
    data_clean = np.asarray(data, dtype=float).reshape(-1)
    data_clean = data_clean[np.isfinite(data_clean)]
    if data_clean.size < 10:
        print(f"{param_name}: 数据点不足 ({data_clean.size})")
        return np.empty((0, 4), dtype=float)

    if data_clean.size > 50000:
        labels = cluster_1d_by_eps(data_clean, eps_val, min_pts)
    else:
        labels = dbscan_1d(data_clean, eps_val, min_pts)

    class_rows: list[list[float]] = []
    n_pulses = data_clean.size
    for class_label in np.unique(labels).tolist():
        if class_label == -1:
            continue
        class_indices = labels == class_label
        class_size = int(np.sum(class_indices))
        if class_size < min_class_ratio * n_pulses:
            continue
        class_data = data_clean[class_indices]
        std_val = float(np.std(class_data, ddof=1)) if class_data.size > 1 else 0.0
        class_rows.append([float(class_label), float(class_size), float(np.mean(class_data)), std_val])

    if class_rows:
        arr = np.asarray(class_rows, dtype=float)
        order = np.argsort(-arr[:, 1], kind="mergesort")
        return arr[order]
    print(f"{param_name}: 未找到有效聚类")
    return np.empty((0, 4), dtype=float)


def dbscan_1d(data: np.ndarray, eps_val: float, min_pts: int) -> np.ndarray:
    x = np.asarray(data, dtype=float).reshape(-1)
    n = x.size
    labels = -np.ones(n, dtype=int)
    if n == 0:
        return labels
    order = np.argsort(x, kind="mergesort")
    xs = x[order]
    left = np.searchsorted(xs, xs - eps_val, side="left")
    right = np.searchsorted(xs, xs + eps_val, side="right")
    core = (right - left) >= min_pts
    core_indices = np.flatnonzero(core)
    cid = 0
    pos = 0
    labels_sorted = -np.ones(n, dtype=int)
    while pos < core_indices.size:
        core_idx = int(core_indices[pos])
        cluster_start = int(left[core_idx])
        cluster_end = int(right[core_idx]) - 1
        pos += 1
        while pos < core_indices.size and int(core_indices[pos]) <= cluster_end:
            next_core = int(core_indices[pos])
            cluster_end = max(cluster_end, int(right[next_core]) - 1)
            cluster_start = min(cluster_start, int(left[next_core]))
            pos += 1
        cid += 1
        labels_sorted[cluster_start: cluster_end + 1] = cid
    labels[order] = labels_sorted
    return labels


def cluster_1d_by_eps(data: np.ndarray, eps_val: float, min_pts: int) -> np.ndarray:
    x = np.asarray(data, dtype=float).reshape(-1)
    labels = -np.ones(x.shape, dtype=int)
    if x.size == 0:
        return labels
    order = np.argsort(x, kind="mergesort")
    xs = x[order]
    gap = np.concatenate(([True], np.diff(xs) > eps_val))
    start_idx = np.flatnonzero(gap).tolist()
    start_idx.append(xs.size)
    cid = 0
    for i in range(len(start_idx) - 1):
        start = start_idx[i]
        end = start_idx[i + 1]
        if end - start >= min_pts:
            cid += 1
            labels[order[start:end]] = cid
    return labels


def match_radar_with_database_detailed(
        valid_params: dict[str, Any], radar_db: Sequence[dict[str, Any]], tolerance: float | None = None
) -> tuple[int, float, dict[str, Any]]:
    matched_id = 0
    match_score = 0.0
    match_details = empty_match_details()
    if tolerance is None:
        tolerance = 0.15
    if not radar_db:
        return matched_id, match_score, match_details

    best_failed_score = -math.inf
    param_specs = [("PRI", "pri_value"), ("RF", "rf_value"), ("PW", "pw_value"), ("DOA", "doa_value"),
                   ("PA", "pa_value")]
    for idx, radar in enumerate(radar_db, start=1):
        score = 0
        total_params = 0
        all_matched = True
        param_match = empty_match_details()
        for param_name, db_field in param_specs:
            detected_values = valid_param_values(valid_params.get(param_name))
            param_match[param_name]["detected"] = len(detected_values) > 0
            param_match[param_name]["detected_values"] = detected_values
            if not detected_values:
                continue
            total_params += 1
            db_values = to_float_list(radar.get(db_field, []))
            if db_values:
                param_match[param_name]["db_values"] = db_values
                this_matched, unmatched_values = all_values_match_database(detected_values, db_values, tolerance)
                param_match[param_name]["matched"] = this_matched
                if this_matched:
                    score += 1
                    param_match[param_name]["reason"] = "matched"
                else:
                    all_matched = False
                    param_match[param_name]["reason"] = f"unmatched values {values_to_string(unmatched_values)}"
            else:
                all_matched = False
                param_match[param_name]["db_values"] = []
                param_match[param_name]["matched"] = False
                param_match[param_name]["reason"] = "missing database parameter"
        current_score = score / max(total_params, 1)
        if all_matched and total_params > 0 and current_score >= 0.8 and current_score > match_score:
            match_score = float(current_score)
            matched_id = idx
            match_details = param_match
        elif matched_id == 0 and current_score > best_failed_score:
            best_failed_score = float(current_score)
            match_details = param_match
    return matched_id, match_score, match_details


def empty_match_details() -> dict[str, dict[str, Any]]:
    return {
        name: {"detected": False, "matched": False, "detected_values": [], "db_values": [], "reason": ""}
        for name in PARAM_NAMES
    }


def valid_param_values(param_data: Any) -> list[float]:
    if param_data is None:
        return []
    arr = np.asarray(param_data, dtype=float)
    if arr.size == 0:
        return []
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    if arr.shape[1] < 3:
        return []
    return [float(value) for value in arr[:, 2].reshape(-1) if math.isfinite(float(value))]


def all_values_match_database(
        detected_values: Sequence[float], db_values: Sequence[float], tolerance: float
) -> tuple[bool, list[float]]:
    matched = True
    unmatched_values: list[float] = []
    clean_db_values = [float(value) for value in db_values if math.isfinite(float(value))]
    if not clean_db_values:
        return False, [float(value) for value in detected_values]
    for value in detected_values:
        one_matched = any(within_relative_tolerance(float(value), db_val, tolerance) for db_val in clean_db_values)
        if not one_matched:
            matched = False
            unmatched_values.append(float(value))
    return matched, unmatched_values


def within_relative_tolerance(value: float, reference: float, tolerance: float) -> bool:
    if not math.isfinite(value) or not math.isfinite(reference):
        return False
    if abs(reference) <= np.finfo(float).eps:
        return abs(value - reference) <= tolerance
    return abs(value - reference) / abs(reference) <= tolerance


def display_match_details(match_details: dict[str, Any]) -> None:
    if not match_details:
        return
    for param_name in PARAM_NAMES:
        detail = match_details.get(param_name, {})
        if detail.get("detected"):
            status = "ok" if detail.get("matched") else "fail"
            print(
                f"  {param_name}: detected={detail.get('detected_values', [])}, "
                f"db={detail.get('db_values', [])}, {status} ({detail.get('reason', '')})"
            )


def safe_database_model_name(db_entry: dict[str, Any], radar_no: int, opt: Options) -> str:
    model_name = to_text(db_entry.get("model_name", ""))
    return model_name if model_name else f"{opt.recognition_model_prefix}_{radar_no}"


def build_radar_database_entry(
        radar_no: int,
        valid_params: dict[str, Any],
        radar_db: Sequence[dict[str, Any]],
        opt: Options,
        model_name: str | None = None,
) -> dict[str, Any] | None:
    if not model_name:
        model_name = unique_database_model_name(f"{opt.recognition_model_prefix}_{radar_no}", radar_db)
    new_radar = {
        "model_name": str(model_name),
        "pri_value": valid_param_values(valid_params.get("PRI")),
        "rf_value": valid_param_values(valid_params.get("RF")),
        "pw_value": valid_param_values(valid_params.get("PW")),
        "doa_value": valid_param_values(valid_params.get("DOA")),
        "pa_value": valid_param_values(valid_params.get("PA")),
        "create_time": datetime.now().strftime("%d-%b-%Y %H:%M:%S"),
        "radar_id": radar_no,
    }
    if not any(new_radar[field] for field in DB_FIELDS.values()):
        return None
    return new_radar


def unique_database_model_name(base_name: str, radar_db: Sequence[dict[str, Any]]) -> str:
    model_name = base_name
    existing = [to_text(entry.get("model_name", "")) for entry in radar_db]
    suffix = 2
    while model_name in existing:
        model_name = f"{base_name}_{suffix}"
        suffix += 1
    return model_name


def input_radar_parameters_dialog(radar_num: int, valid_params: dict[str, Any], opt: Options) -> dict[str, Any] | None:
    defaults = {
        "PRI": values_to_string(valid_param_values(valid_params.get("PRI"))),
        "RF": values_to_string(valid_param_values(valid_params.get("RF"))),
        "PW": values_to_string(valid_param_values(valid_params.get("PW"))),
        "DOA": values_to_string(valid_param_values(valid_params.get("DOA"))),
        "PA": values_to_string(valid_param_values(valid_params.get("PA"))),
    }
    default_model_name = f"{opt.recognition_model_prefix}_{radar_num}"

    try:
        import tkinter as tk

        result: dict[str, str] | None = None
        root = tk.Tk()
        root.title(f"注册雷达 {radar_num}")
        root.resizable(False, False)
        root.configure(padx=0, pady=8)

        field_specs = [
            ("雷达模型名称:", "model_name", default_model_name),
            ("PRI 值:", "pri", defaults["PRI"]),
            ("RF/CF 值:", "rf", defaults["RF"]),
            ("PW 值:", "pw", defaults["PW"]),
            ("DOA 值:", "doa", defaults["DOA"]),
            ("PA 值:", "pa", defaults["PA"]),
        ]
        entries: dict[str, tk.Entry] = {}
        for row, (label_text, key, default_value) in enumerate(field_specs):
            label = tk.Label(root, text=label_text, anchor="w")
            label.grid(row=row * 2, column=0, sticky="ew", padx=0, pady=(0, 1))
            entry = tk.Entry(root, width=52)
            entry.insert(0, default_value)
            entry.grid(row=row * 2 + 1, column=0, sticky="ew", padx=0, pady=(0, 7))
            entries[key] = entry

        entries["model_name"].selection_range(0, tk.END)
        entries["model_name"].focus_set()

        button_frame = tk.Frame(root)
        button_frame.grid(row=len(field_specs) * 2, column=0, sticky="e", padx=0, pady=(2, 0))

        def on_ok() -> None:
            nonlocal result
            result = {key: entry.get().strip() for key, entry in entries.items()}
            root.destroy()

        def on_cancel() -> None:
            nonlocal result
            result = None
            root.destroy()

        ok_button = tk.Button(button_frame, text="确定", width=8, command=on_ok)
        cancel_button = tk.Button(button_frame, text="取消", width=8, command=on_cancel)
        ok_button.pack(side=tk.LEFT, padx=(0, 7))
        cancel_button.pack(side=tk.LEFT, padx=(0, 3))
        root.bind("<Return>", lambda _event: on_ok())
        root.bind("<Escape>", lambda _event: on_cancel())
        root.protocol("WM_DELETE_WINDOW", on_cancel)

        root.update_idletasks()
        width = root.winfo_width()
        height = root.winfo_height()
        x = (root.winfo_screenwidth() - width) // 2
        y = (root.winfo_screenheight() - height) // 2
        root.geometry(f"{width}x{height}+{x}+{y}")
        root.attributes("-topmost", True)
        root.after(200, lambda: root.attributes("-topmost", False))
        root.mainloop()

        if result is None:
            return None
        model_name = result["model_name"] or default_model_name
        pri = result["pri"] or defaults["PRI"]
        rf = result["rf"] or defaults["RF"]
        pw = result["pw"] or defaults["PW"]
        doa = result["doa"] or defaults["DOA"]
        pa = result["pa"] or defaults["PA"]
    except Exception:
        print("交互式数据库对话框不可用，回退到命令行输入")
        try:
            model_name = _console_prompt(f"雷达模型名称 [{default_model_name}]: ", default=default_model_name)
            pri = _console_prompt(f"PRI 值 [{defaults['PRI']}]: ", default=str(defaults["PRI"])) or defaults["PRI"]
            rf = _console_prompt(f"RF/CF 值 [{defaults['RF']}]: ", default=str(defaults["RF"])) or defaults["RF"]
            pw = _console_prompt(f"PW 值 [{defaults['PW']}]: ", default=str(defaults["PW"])) or defaults["PW"]
            doa = _console_prompt(f"DOA 值 [{defaults['DOA']}]: ", default=str(defaults["DOA"])) or defaults["DOA"]
            pa = _console_prompt(f"PA 值 [{defaults['PA']}]: ", default=str(defaults["PA"])) or defaults["PA"]
        except (EOFError, OSError, ValueError):
            print("交互式数据库对话框不可用，使用自动添加设置")
            return None

    if not model_name:
        model_name = default_model_name
    return {
        "model_name": model_name,
        "pri_value": parse_input_values(pri),
        "rf_value": parse_input_values(rf),
        "pw_value": parse_input_values(pw),
        "doa_value": parse_input_values(doa),
        "pa_value": parse_input_values(pa),
        "create_time": datetime.now().strftime("%d-%b-%Y %H:%M:%S"),
        "radar_id": radar_num,
    }


def parse_input_values(input_str: Any) -> list[float]:
    text = str(input_str).strip()
    if not text:
        return []
    try:
        parsed = ast.literal_eval(text)
        values = to_float_list(parsed)
        if values:
            return values
    except Exception:
        pass
    values: list[float] = []
    text = text.replace("[", " ").replace("]", " ").replace(";", ",")
    for token in re.split(r"[,\s]+", text):
        if not token:
            continue
        try:
            value = float(token)
        except ValueError:
            continue
        if math.isfinite(value):
            values.append(value)
    return values


def add_radar_to_database(radar_db: Sequence[dict[str, Any]], new_radar: dict[str, Any], db_file: Path) -> list[
    dict[str, Any]]:
    updated = normalize_radar_database(radar_db)
    normalized_new = normalize_radar_entry(new_radar)
    updated.append(normalized_new)
    save_radar_database(updated, db_file)
    print(f"雷达数据库已更新；当前模型数: {len(updated)}")
    return updated


def display_radar_database(radar_db: Sequence[dict[str, Any]]) -> None:
    if not radar_db:
        print("\n当前雷达数据库为空")
        return
    print("\n========== 雷达数据库 ==========")
    print(f"{'No.':<4} {'Model':<24} {'Pulse params':<20} {'Created':<20}")
    print("-" * 100)
    for idx, entry in enumerate(radar_db, start=1):
        param_str = (
            f"PRI:{values_to_string(entry.get('pri_value', []))} "
            f"RF:{values_to_string(entry.get('rf_value', []))} "
            f"PW:{values_to_string(entry.get('pw_value', []))} "
            f"DOA:{values_to_string(entry.get('doa_value', []))} "
            f"PA:{values_to_string(entry.get('pa_value', []))}"
        )
        print(
            f"{idx:<4d} {to_text(entry.get('model_name', '')):<24} {param_str:<20} {to_text(entry.get('create_time', '')):<20}")
    print("====================================")


def values_to_string(values: Any) -> str:
    clean = [float(value) for value in to_float_list(values) if math.isfinite(float(value))]
    return ",".join(f"{value:.6g}" for value in clean)


def write_accuracy_report(truth: np.ndarray, labels: np.ndarray, output_file: Path) -> dict[str, Any] | None:
    if truth.size != labels.size or labels.size == 0:
        return None
    truth = truth.reshape(-1)
    labels = labels.reshape(-1)
    valid_truth = np.isfinite(truth)
    if np.unique(truth[valid_truth]).size < 2:
        return None

    total_pulses = labels.size
    classified_pulses = int(np.sum(labels > 0))
    missed_pulses = int(total_pulses - classified_pulses)
    predicted_labels = np.unique(labels[labels > 0])

    sort_label: list[int] = []
    matched_radar_id: list[float] = []
    label_pulses: list[int] = []
    correct_pulses: list[int] = []
    wrong_pulses: list[int] = []
    label_accuracy_percent: list[float] = []

    total_correct = 0
    print("\n========== 准确率报告 (使用RadarID列) ==========")
    for radar_label in predicted_labels.tolist():
        ids = truth[labels == radar_label]
        ids = ids[np.isfinite(ids)]
        if ids.size == 0:
            continue
        unique_ids, inverse = np.unique(ids, return_inverse=True)
        counts = np.bincount(inverse)
        best_idx = int(np.argmax(counts))
        best_count = int(counts[best_idx])
        n_label = int(ids.size)
        n_wrong = n_label - best_count
        acc = best_count / max(n_label, 1)
        total_correct += best_count

        sort_label.append(int(radar_label))
        matched_radar_id.append(float(unique_ids[best_idx]))
        label_pulses.append(n_label)
        correct_pulses.append(best_count)
        wrong_pulses.append(n_wrong)
        label_accuracy_percent.append(acc * 100)
        print(
            f"  分类标签 {int(radar_label):<3d} -> RadarID {unique_ids[best_idx]:<5g}: "
            f"正确 {best_count}/{n_label}, 准确率 {acc * 100:.2f}%"
        )

    wrong_classified = classified_pulses - total_correct
    overall_accuracy = total_correct / max(total_pulses, 1)
    classified_accuracy = total_correct / max(classified_pulses, 1)
    coverage = classified_pulses / max(total_pulses, 1)
    average_sort_accuracy = (float(np.mean(label_accuracy_percent)) / 100) if label_accuracy_percent else 0.0

    print("----------------------------------------------------------")
    print(f"正确脉冲: {total_correct}")
    print(f"错误分类脉冲: {wrong_classified}")
    print(f"遗漏/未分类脉冲: {missed_pulses}")
    print(f"已分类脉冲: {classified_pulses}/{total_pulses} (覆盖率 {coverage * 100:.2f}%)")
    print(f"分类准确率: {classified_accuracy * 100:.2f}%")
    print(f"总体准确率: {overall_accuracy * 100:.2f}% (未分类脉冲视为不正确)")
    print(f"平均分选准确率: {average_sort_accuracy * 100:.2f}%")

    rows = zip(sort_label, matched_radar_id, label_pulses, correct_pulses, wrong_pulses, label_accuracy_percent)
    write_rows(
        output_file,
        ["SortLabel", "MatchedRadarID", "LabelPulses", "CorrectPulses", "WrongPulses", "LabelAccuracyPercent"],
        list(rows),
    )
    print(f"准确率报告已保存到: {output_file}")

    return {
        "TotalPulses": int(total_pulses),
        "ClassifiedPulses": int(classified_pulses),
        "MissedPulses": int(missed_pulses),
        "CorrectPulses": int(total_correct),
        "WrongClassifiedPulses": int(wrong_classified),
        "Coverage": float(coverage),
        "ClassifiedAccuracy": float(classified_accuracy),
        "OverallAccuracy": float(overall_accuracy),
        "AverageSortAccuracy": float(average_sort_accuracy),
    }


def main(argv: Sequence[str] | None = None) -> int:
    args = _bounded_cli_args(argv)
    data_file = args[0] if args and not args[0].startswith("-") else None
    rest = args[1:] if data_file is not None else args
    ceshi_with_recognition(data_file, *rest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
