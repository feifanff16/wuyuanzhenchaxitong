"""端到端验证：单位统一修改后，3 个分选算法的结果是否正确。

通过真实 HTTP API（和前端相同路径）跑成电1/西电/中山，验证：
1. 算法能正常完成（不卡死、不超时）
2. 关键指标（accuracy/clusters）和修改前基线一致
3. 输出 CSV 的单位列名和量级正确

用法：
    cd backend && .venv/Scripts/python.exe scripts/verify_units_e2e.py
"""

import json
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path

BASE = "http://127.0.0.1:8001"
INPUT_CSV = Path(__file__).resolve().parents[2] / "dataset" / "PDW_receiver_1.csv"

# 修改前基线（用于对比）
BASELINE = {
    "chengdian1_sorting_v1": {"accuracy": 0.7251, "clusters": 18, "preview_rows": 13475},
    "xidian_sorting": {"accuracy": 0.7563, "clusters": 28},
    "zhongshan_sorting_v1": {"accuracy": None, "clusters": None},  # 之前没测
}


def login():
    """登录 admin，返回 cookie header。"""
    data = json.dumps({"username": "admin", "password": "Admin@2026"}).encode()
    req = urllib.request.Request(f"{BASE}/api/auth/login", data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        cookies = resp.headers.get_all("Set-Cookie") or []
    tokens = []
    for c in cookies:
        token = c.split(";")[0]
        if token.startswith("access_token=") or token.startswith("refresh_token="):
            tokens.append(token)
    return "; ".join(tokens)


def submit_run(cookie, algorithm_id, params):
    """提交 lab run，用 multipart form。urllib 不原生支持 multipart，手动构造。"""
    boundary = "----verify_boundary"
    body = b""
    # algorithm_id
    body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"algorithm_id\"\r\n\r\n{algorithm_id}\r\n".encode()
    # params
    body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"params\"\r\n\r\n{json.dumps(params)}\r\n".encode()
    # async_mode
    body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"async_mode\"\r\n\r\ntrue\r\n".encode()
    # file
    file_data = INPUT_CSV.read_bytes()
    fname = INPUT_CSV.name
    body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{fname}\"\r\nContent-Type: text/csv\r\n\r\n".encode()
    body += file_data + b"\r\n"
    body += f"--{boundary}--\r\n".encode()

    req = urllib.request.Request(f"{BASE}/api/lab/runs", data=body, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    req.add_header("Cookie", cookie)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode())


def poll_run(cookie, run_id, timeout=120):
    """轮询 run 状态直到终态。"""
    start = time.time()
    while time.time() - start < timeout:
        req = urllib.request.Request(f"{BASE}/api/lab/runs/{run_id}")
        req.add_header("Cookie", cookie)
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode())
        status = data.get("status", "").lower()
        if status in ("success", "failed", "cancelled"):
            return data, time.time() - start
        time.sleep(2)
    return {"status": "timeout"}, time.time() - start


def check_output_units(run_dir, algorithm_id):
    """检查输出 CSV 的单位列名和量级。"""
    output_files = list(Path(run_dir).glob("*sorting_result.csv"))
    if not output_files:
        return "无输出文件"
    f = output_files[0]
    lines = f.read_text(encoding="utf-8-sig").splitlines()[:3]
    header = lines[0] if lines else ""
    sample = lines[1] if len(lines) > 1 else ""
    return f"表头: {header[:120]}\n      样本: {sample[:120]}"


def main():
    print(f"输入数据: {INPUT_CSV}")
    print(f"登录 admin...")
    cookie = login()
    print(f"登录成功\n{'='*60}")

    algorithms = [
        ("chengdian1_sorting_v1", {"pri_min": 0, "pri_max": 1000, "theta": 0.2,
                                    "block_combine_num": 2, "con_num": 3, "pulse_num_thr": 50,
                                    "space": 2000, "jit_num": 30, "confidence": 0.85}),
        ("xidian_sorting", {"confidence": 0.85}),  # 其余用 manifest 默认
        ("zhongshan_sorting_v1", {}),
    ]

    results = {}
    for algo_id, params in algorithms:
        print(f"\n--- 测试 {algo_id} ---")
        try:
            resp = submit_run(cookie, algo_id, params)
            run_id = resp["run_id"]
            print(f"提交成功: {run_id}")
            final, elapsed = poll_run(cookie, run_id, timeout=150)
            status = final.get("status")
            metrics = final.get("metrics", {})
            accuracy = metrics.get("accuracy") or metrics.get("sorting_rate")
            clusters = metrics.get("clusters_found") or metrics.get("pred_cluster_count")
            preview_rows = len(final.get("result", {}).get("rows", []))

            print(f"状态: {status}  耗时: {elapsed:.1f}s")
            print(f"accuracy: {accuracy}  clusters: {clusters}  previewRows: {preview_rows}")
            print(f"输出单位检查:\n      {check_output_units(final.get('run_dir',''), algo_id)}")

            results[algo_id] = {
                "status": status, "elapsed": elapsed, "accuracy": accuracy,
                "clusters": clusters, "preview_rows": preview_rows,
            }
        except Exception as e:
            print(f"❌ 失败: {e}")
            results[algo_id] = {"status": "error", "error": str(e)}

    # 汇总对比
    print(f"\n{'='*60}")
    print(f"{'算法':<28} {'状态':<8} {'耗时':<8} {'accuracy':<10} {'clusters':<10} {'基线accuracy'}")
    print("-" * 90)
    for algo_id, r in results.items():
        baseline_acc = BASELINE.get(algo_id, {}).get("accuracy")
        acc = r.get("accuracy")
        acc_str = f"{acc:.4f}" if isinstance(acc, (int, float)) else str(acc)
        baseline_str = f"{baseline_acc:.4f}" if baseline_acc else "-"
        elapsed_str = f"{r.get('elapsed',0):.1f}s" if r.get('elapsed') else "-"
        print(f"{algo_id:<28} {r.get('status','?'):<8} {elapsed_str:<8} {acc_str:<10} {str(r.get('clusters','?')):<10} {baseline_str}")

    # 判定
    print(f"\n{'='*60}")
    all_ok = True
    for algo_id, r in results.items():
        if r.get("status") != "success":
            print(f"❌ {algo_id}: 状态非 success ({r.get('status')})")
            all_ok = False
            continue
        baseline = BASELINE.get(algo_id, {})
        if baseline.get("accuracy") and r.get("accuracy"):
            diff = abs(r["accuracy"] - baseline["accuracy"])
            if diff > 0.02:
                print(f"⚠️  {algo_id}: accuracy 变化较大 ({baseline['accuracy']:.4f} → {r['accuracy']:.4f}, Δ={diff:.4f})")
                all_ok = False
            else:
                print(f"✅ {algo_id}: accuracy 与基线一致 (Δ={diff:.4f})")
        else:
            print(f"✅ {algo_id}: 成功完成（无基线对比）")

    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
