"""Benchmark each algorithm individually with per-algorithm timeout."""
import sys, os, time, json, types, traceback, importlib.util, warnings, subprocess, shutil
from pathlib import Path

warnings.filterwarnings("ignore")
BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings
from app.utils.safe_subprocess import run_checked

STORAGE_ROOT = Path(settings.STORAGE_ROOT)
MPL_CACHE_DIR = STORAGE_ROOT / "cache" / "matplotlib"
MPL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
INPUT_CSV = STORAGE_ROOT / "lab_runs/LAB_2BF6EDB4/PDW_receiver_1.csv"
ALGOS = Path(settings.ALGORITHM_ROOT)
TIMEOUT = 600  # per-algorithm timeout

# First: sample a smaller dataset for algorithms that are too slow
SAMPLE_CSV = STORAGE_ROOT / "lab_runs/BENCH/sample_10k.csv"
SAMPLE_CSV.parent.mkdir(parents=True, exist_ok=True)

# Copy header + first 10000 data rows
with open(INPUT_CSV, "r", encoding="utf-8-sig") as src:
    header = src.readline()
    lines = [header]
    for i, line in enumerate(src):
        if i >= 10000:
            break
        lines.append(line)
SAMPLE_CSV.write_text("".join(lines), encoding="utf-8-sig")
print(f"Sample CSV: {SAMPLE_CSV} ({len(lines)-1} rows)")

results = []


def run_one(category, algo_id, entry_file, params, input_csv, label=""):
    out_dir = STORAGE_ROOT / "lab_runs/BENCH" / algo_id
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    script = (
        "import sys,os,json,types,time,warnings\n"
        "warnings.filterwarnings('ignore')\n"
        "if 'numba' not in sys.modules:\n"
        " try:\n  import numba\n"
        " except:\n"
        "  m=type(sys)('numba');m.njit=lambda *a,**kw:a[0]if a and callable(a[0])and len(a)==1 and not kw else(lambda f:f)\n"
        "  m.prange=range;sys.modules['numba']=m\n"
        "import importlib.util\n"
        f"spec=importlib.util.spec_from_file_location('alg',{str(entry_file)!r})\n"
        "mod=importlib.util.module_from_spec(spec)\n"
        f"sys.path.insert(0,{str(entry_file.parent)!r})\n"
        "spec.loader.exec_module(mod)\n"
        f"result=mod.run({json.dumps({'task_id':'B','run_id':'B','input_file':str(input_csv),'output_dir':str(out_dir),'params':params or {},'algorithm':{'algorithm_id':algo_id}})})\n"
        "print('RESULT:'+json.dumps({'ok':True,'clusters':result.get('clusters_found')or result.get('emitters_recognized')or'?'},ensure_ascii=False))\n"
    )

    print(f"  {label}", end="", flush=True)
    start = time.perf_counter()
    try:
        child_env = os.environ.copy()
        child_env["MPLCONFIGDIR"] = str(MPL_CACHE_DIR)
        p = run_checked(
            [sys.executable, "-B", "-c", script],
            cwd=str(out_dir), capture_output=True, text=True, timeout=TIMEOUT,
            env=child_env,
        )
        elapsed = time.perf_counter() - start
        if p.returncode != 0:
            err = (p.stderr or p.stdout or "failed")[-200:].replace("\n", " ")
            results.append((category, algo_id, label, "FAIL", round(elapsed, 1), err))
            print(f"\r  {label} FAIL {elapsed:.0f}s: {err[:100]}")
        else:
            for line in p.stdout.splitlines():
                if line.startswith("RESULT:"):
                    data = json.loads(line[7:])
                    results.append((category, algo_id, label, "OK", round(elapsed, 1),
                                    f"output={data.get('clusters', '?')}"))
                    print(f"\r  {label} OK  {elapsed:.1f}s  {data.get('clusters','?')}")
                    return
            results.append((category, algo_id, label, "OK", round(elapsed, 1), ""))
            print(f"\r  {label} OK  {elapsed:.1f}s")
    except subprocess.TimeoutExpired:
        elapsed = time.perf_counter() - start
        results.append((category, algo_id, label, "SLOW", round(elapsed, 1), f">{TIMEOUT}s"))
        print(f"\r  {label} SLOW >{TIMEOUT}s")
    except Exception:
        elapsed = time.perf_counter() - start
        results.append((category, algo_id, label, "ERR", round(elapsed, 1), traceback.format_exc()[-100:]))
        print(f"\r  {label} ERR")


# ── Sorting ─────────────────────────────────────────────────────
print("\n=== SORTING (full: 509k rows) ===")
for mf in sorted(ALGOS.glob("*/manifest.json")):
    m = json.loads(mf.read_text(encoding="utf-8"))
    if m.get("algorithm_type") != "sorting" or m.get("enabled") is False:
        continue
    algo_id = m["algorithm_id"]
    entry = mf.parent / m.get("entry", "main.py")
    params = dict(m.get("params", {}))
    run_one("Sort", algo_id, entry, params, INPUT_CSV, algo_id)

# For algorithms that timed out on full data, try 10k sample
print("\n=== SORTING (sample: 10k rows) ===")
for cat, algo_id, label, status, elapsed, note in results:
    if cat == "Sort" and status in ("SLOW", "FAIL"):
        for mf in ALGOS.glob("*/manifest.json"):
            m = json.loads(mf.read_text(encoding="utf-8"))
            if m.get("algorithm_id") == algo_id:
                entry = mf.parent / m.get("entry", "main.py")
                params = dict(m.get("params", {}))
                run_one("Sort", algo_id, entry, params, SAMPLE_CSV, f"{algo_id} (10k)")
                break

# Use first successful sorting output for recognition
recog_input = None
for d in sorted((STORAGE_ROOT / "lab_runs/BENCH").iterdir(), key=lambda x: x.name):
    for f in d.glob("*sorting_result*.csv"):
        recog_input = f
        break
    if recog_input:
        break

if recog_input:
    print(f"\nRecognition input: {recog_input.name}")
else:
    recog_input = SAMPLE_CSV
    print(f"\nFallback to sample CSV for recognition")

# ── Recognition ─────────────────────────────────────────────────
print("\n=== RECOGNITION ===")
for mf in sorted(ALGOS.glob("*/manifest.json")):
    m = json.loads(mf.read_text(encoding="utf-8"))
    if m.get("algorithm_type") != "recognition" or m.get("enabled") is False:
        continue
    algo_id = m["algorithm_id"]
    entry = mf.parent / m.get("entry", "main.py")
    params = dict(m.get("params", {}))
    if not entry.exists():
        results.append(("Recog", algo_id, algo_id, "SKIP", 0, "no entry"))
        continue
    run_one("Recog", algo_id, entry, params, recog_input, algo_id)

# ── Summary ─────────────────────────────────────────────────────
print("\n" + "=" * 80)
print(f"{'Type':6} {'Algorithm':38} {'Status':5} {'Time(s)':>8}  Note")
print("-" * 80)
for cat, algo, label, status, elapsed, note in results:
    print(f"{cat:6} {algo:38} {status:5} {elapsed:>8.1f}  {note}")
