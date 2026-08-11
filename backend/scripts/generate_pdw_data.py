"""PDW 模拟数据生成器 — 10万个脉冲，10个辐射源，不同工作模式。"""

import csv
import random
import math
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings

random.seed(42)

# 10个辐射源定义
EMITTERS = [
    {"id": "EC_001", "type": "搜索雷达", "radar": "机载搜索雷达", "mode": "搜索",
     "rf_center": 8500, "rf_span": 200, "pw_center": 2.0, "pw_span": 0.5,
     "pa_center": -45, "pa_span": 10, "doa_center": 65, "doa_span": 5,
     "pri_us": 1000, "pri_jitter": 50, "pulse_count": 12000},
    {"id": "EC_002", "type": "火控雷达", "radar": "地面火控雷达", "mode": "跟踪",
     "rf_center": 9200, "rf_span": 100, "pw_center": 0.5, "pw_span": 0.2,
     "pa_center": -35, "pa_span": 5, "doa_center": 40, "doa_span": 3,
     "pri_us": 500, "pri_jitter": 20, "pulse_count": 15000},
    {"id": "EC_003", "type": "导航雷达", "radar": "舰载导航雷达", "mode": "导航",
     "rf_center": 1500, "rf_span": 300, "pw_center": 5.0, "pw_span": 2.0,
     "pa_center": -55, "pa_span": 15, "doa_center": 90, "doa_span": 10,
     "pri_us": 2000, "pri_jitter": 100, "pulse_count": 8000},
    {"id": "EC_004", "type": "预警雷达", "radar": "空中预警雷达", "mode": "预警",
     "rf_center": 3000, "rf_span": 500, "pw_center": 10.0, "pw_span": 3.0,
     "pa_center": -60, "pa_span": 10, "doa_center": 30, "doa_span": 15,
     "pri_us": 3000, "pri_jitter": 200, "pulse_count": 6000},
    {"id": "EC_005", "type": "制导雷达", "radar": "导弹制导雷达", "mode": "制导",
     "rf_center": 10500, "rf_span": 80, "pw_center": 0.3, "pw_span": 0.1,
     "pa_center": -30, "pa_span": 5, "doa_center": 50, "doa_span": 2,
     "pri_us": 300, "pri_jitter": 10, "pulse_count": 18000},
    {"id": "EC_006", "type": "搜索雷达", "radar": "地面搜索雷达", "mode": "搜索",
     "rf_center": 5500, "rf_span": 400, "pw_center": 3.0, "pw_span": 1.0,
     "pa_center": -50, "pa_span": 12, "doa_center": 75, "doa_span": 8,
     "pri_us": 1500, "pri_jitter": 80, "pulse_count": 10000},
    {"id": "EC_007", "type": "跟踪雷达", "radar": "相控阵跟踪雷达", "mode": "跟踪",
     "rf_center": 9800, "rf_span": 150, "pw_center": 1.0, "pw_span": 0.3,
     "pa_center": -40, "pa_span": 8, "doa_center": 55, "doa_span": 4,
     "pri_us": 800, "pri_jitter": 30, "pulse_count": 13000},
    {"id": "EC_008", "type": "高度表", "radar": "无线电高度表", "mode": "测高",
     "rf_center": 4300, "rf_span": 50, "pw_center": 0.2, "pw_span": 0.05,
     "pa_center": -25, "pa_span": 5, "doa_center": 85, "doa_span": 3,
     "pri_us": 100, "pri_jitter": 5, "pulse_count": 20000},
    {"id": "EC_009", "type": "合成孔径雷达", "radar": "机载SAR", "mode": "成像",
     "rf_center": 9600, "rf_span": 600, "pw_center": 20.0, "pw_span": 5.0,
     "pa_center": -55, "pa_span": 20, "doa_center": 20, "doa_span": 10,
     "pri_us": 400, "pri_jitter": 40, "pulse_count": 7000},
    {"id": "EC_010", "type": "电子对抗", "radar": "干扰机", "mode": "干扰",
     "rf_center": 8000, "rf_span": 1000, "pw_center": 8.0, "pw_span": 4.0,
     "pa_center": -20, "pa_span": 10, "doa_center": 60, "doa_span": 20,
     "pri_us": 100, "pri_jitter": 50, "pulse_count": 21000},
]

# 调整总脉冲数到10万
total_factor = 100000 / sum(e["pulse_count"] for e in EMITTERS)
for e in EMITTERS:
    e["pulse_count"] = max(1, int(e["pulse_count"] * total_factor))


def generate_pulses(emitter: dict, base_toa: float) -> list[dict]:
    pulses = []
    toa = base_toa
    for i in range(emitter["pulse_count"]):
        pri = emitter["pri_us"] + random.uniform(-emitter["pri_jitter"], emitter["pri_jitter"])
        pri = max(10, pri)
        toa += pri

        rf = emitter["rf_center"] + random.gauss(0, emitter["rf_span"] / 6)
        rf = round(rf, 1)

        pw = emitter["pw_center"] + random.gauss(0, emitter["pw_span"] / 6)
        pw = round(max(0.05, pw), 2)

        pa = emitter["pa_center"] + random.gauss(0, emitter["pa_span"] / 6)
        pa = round(min(0, max(-90, pa)), 1)

        doa = emitter["doa_center"] + random.gauss(0, emitter["doa_span"] / 6)
        doa = round(max(0, min(180, doa)), 1)

        amplitude = round(10 ** ((pa + 100) / 20) * random.uniform(0.8, 1.2), 1)

        pulses.append({
            "pulse_index": i,
            "toa_us": round(toa, 2),
            "rf_MHz": rf,
            "pw_us": pw,
            "pa_dBm": pa,
            "doa_deg": doa,
            "amplitude": amplitude,
            "emitter_id": emitter["id"],
        })
    return pulses


def default_output_dir() -> Path:
    return Path(settings.STORAGE_ROOT) / "sample_data"


def main():
    output_dir = default_output_dir()
    output_dir.mkdir(parents=True, exist_ok=True)

    # 生成所有脉冲
    all_pulses = []
    base_toa = 0.0
    for emitter in EMITTERS:
        pulses = generate_pulses(emitter, base_toa)
        all_pulses.extend(pulses)
        base_toa = pulses[-1]["toa_us"] + random.uniform(5000, 20000)

    # 按 TOA 排序
    all_pulses.sort(key=lambda p: p["toa_us"])
    for i, p in enumerate(all_pulses):
        p["pulse_index"] = i

    # 写入 CSV
    csv_path = output_dir / "pdw_sample_100k.csv"
    fields = ["pulse_index", "toa_us", "rf_MHz", "pw_us", "pa_dBm", "doa_deg", "amplitude", "emitter_id"]
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(all_pulses)

    print(f"Generated {len(all_pulses)} pulses → {csv_path}")
    print(f"File size: {csv_path.stat().st_size / 1024 / 1024:.1f} MB")

    # 辐射源统计
    print("\nEmitter summary:")
    for e in EMITTERS:
        ep = [p for p in all_pulses if p["emitter_id"] == e["id"]]
        if ep:
            rfs = [p["rf_MHz"] for p in ep]
            pws = [p["pw_us"] for p in ep]
            print(f"  {e['id']}: {len(ep)} pulses, RF {min(rfs):.0f}-{max(rfs):.0f} MHz, PW {min(pws):.2f}-{max(pws):.2f} μs, mode={e['mode']}")


if __name__ == "__main__":
    main()
