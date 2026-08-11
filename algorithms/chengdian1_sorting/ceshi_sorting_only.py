from __future__ import annotations

import argparse
import contextlib
import csv
import io
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
DEPENDENCY_DIR = Path(r"C:\Users\Meng\Desktop\ceshi\transform")
for module_dir in (SCRIPT_DIR, DEPENDENCY_DIR):
    if module_dir.is_dir() and str(module_dir) not in sys.path:
        sys.path.insert(0, str(module_dir))

from connect_select_pro import connect_select_pro


DEFAULT_COLUMN_NAMES = ["RadarID", "TOA", "DOA", "CF", "PW", "PA"]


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
    
    # 输出附加选项
    write_radar_toa_file: bool = True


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


def ceshi_sorting_only(data_file: str | Path | None = None, *varargin: Any) -> tuple[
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
    plot_folder = Path(opt.plot_folder) if opt.plot_folder else Path(f"{base_output}_balanced_plots")
    write_label_file(original_table, new_labels, label_file)
    write_signature_file(final_features, sig_file)
    write_fragment_file(pieces, piece_to_final, frag_file)
    accuracy_stats = write_accuracy_report(pdw[:, 0], new_labels, acc_file)
    if opt.plot_results:
        plot_radar_figures(labels_sorted, toa_us, cf, pw, pa, plot_folder, opt)

    classified = int(np.sum(new_labels > 0))
    print("\n========== 最终结果 ==========")
    print(f"分选雷达数: {len(final_features)}")
    print(f"分类脉冲: {classified}/{new_labels.size} ({100 * classified / max(new_labels.size, 1):.2f}%)")
    print(f"标签文件: {label_file}")
    print(f"特征文件: {sig_file}")
    print(f"片段文件: {frag_file}")
    print(f"准确率文件: {acc_file}")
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


def ceshi_with_recognition(data_file: str | Path | None = None, *varargin: Any):
    return ceshi_sorting_only(data_file, *varargin)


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
        table_rows = [[_format_csv_number(_to_float(row[i]) if i < len(row) else np.nan) for i in range(ncols)] for row in rows]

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
        elif key in {"writeadtoa", "writeradartoa", "writeradartoafile"}:
            opt.write_radar_toa_file = to_bool(val)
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


def channelize_cells(widx: np.ndarray, cf: np.ndarray, doa: np.ndarray, pw: np.ndarray, opt: Options) -> list[np.ndarray]:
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
    return [cidx[edges[k] : edges[k + 1]] for k in range(n_parts)]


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


def make_piece(sel: np.ndarray, toa: np.ndarray, cf: np.ndarray, doa: np.ndarray, pw: np.ndarray, pa: np.ndarray) -> Piece:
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
    cf_score = min(cf_diff / max(opt.merge_cf, np.finfo(float).eps), cf_diff / max(opt.merge_cf_loose, np.finfo(float).eps))
    pw_score = min(pw_diff / max(opt.merge_pw, np.finfo(float).eps), pw_diff / max(opt.merge_pw_loose, np.finfo(float).eps))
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


def label_candidate(idx: np.ndarray, toa: np.ndarray, cf: np.ndarray, doa: np.ndarray, pw: np.ndarray, pa: np.ndarray) -> Piece:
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


def write_label_file(table: OriginalTable, labels: np.ndarray, output_file: Path) -> None:
    header = list(table.header)
    rows = [list(row) for row in table.rows]
    sort_idx = ensure_column(header, "SortLabel")

    for i, row in enumerate(rows):
        while len(row) < len(header):
            row.append("")
        row[sort_idx] = str(int(labels[i])) if i < labels.size else "0"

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
    ceshi_sorting_only(data_file, *rest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

