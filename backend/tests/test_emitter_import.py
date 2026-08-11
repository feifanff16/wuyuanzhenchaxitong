from __future__ import annotations

import pytest


pytestmark = pytest.mark.usefixtures("storage_root")


def _csv_file(content: str):
    return {"file": ("targets.csv", content.encode("utf-8-sig"), "text/csv")}


def test_import_emitters_csv_maps_prior_fields_to_target_page(user_a_client):
    content = (
        "目标ID,目标名称,辐射源类型,雷达体制,平台类型,工作模式,频率范围(MHz),脉宽范围(μs),PRI特征,DOA范围(°),是否确认,出现次数,备注\n"
        'EM_IMPORT_001,导入目标A,搜索雷达,机载搜索雷达,空中平台,搜索,"8500.0,8700.0","0.8,2.0",固定,"60.0,70.0",是,3,先验导入\n'
    )

    resp = user_a_client.post("/api/emitters/imports", files=_csv_file(content))
    assert resp.status_code == 201, resp.text
    payload = resp.json()
    assert payload["created_count"] == 1
    assert payload["updated_count"] == 0
    assert payload["skipped_count"] == 0

    item = payload["items"][0]
    assert item["emitter_id"] == "EM_IMPORT_001"
    assert item["emitter_name"] == "导入目标A"
    assert item["emitter_type"] == "搜索雷达"
    assert item["radar_type"] == "机载搜索雷达"
    assert item["platform_type"] == "空中平台"
    assert item["work_mode"] == "搜索"
    assert item["frequency_range_MHz"] == "8500.0,8700.0"
    assert item["pw_range_us"] == "0.8,2.0"
    assert item["pri_feature"] == "固定"
    assert item["doa_range_deg"] == "60.0,70.0"
    assert item["is_confirmed_target"] is True
    assert item["appear_count"] == 3
    assert item["description"] == "先验导入"
    assert item["can_manage"] is True

    detail = user_a_client.get("/api/emitters/EM_IMPORT_001")
    assert detail.status_code == 200
    assert detail.json()["description"] == "先验导入"


def test_emitter_update_accepts_fields_shown_in_target_edit_dialog(user_a_client):
    resp = user_a_client.post("/api/emitters", json={"emitter_name": "待编辑目标"})
    assert resp.status_code == 201, resp.text
    emitter_id = resp.json()["emitter_id"]

    resp = user_a_client.put(f"/api/emitters/{emitter_id}", json={
        "work_mode": "跟踪",
        "frequency_range_MHz": "9000.0,9100.0",
        "pw_range_us": "1.0,2.0",
        "pri_feature": "抖动",
        "doa_range_deg": "30.0,40.0",
    })
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["work_mode"] == "跟踪"
    assert payload["frequency_range_MHz"] == "9000.0,9100.0"
    assert payload["pw_range_us"] == "1.0,2.0"
    assert payload["pri_feature"] == "抖动"
    assert payload["doa_range_deg"] == "30.0,40.0"


def test_save_priority_prior_keeps_pri_feature_for_target_page(user_a_client):
    resp = user_a_client.post("/api/emitters/priority-priors", json={
        "radarName": "目标雷达A",
        "rfRange": [8500.0, 8700.0],
        "pwRange": [0.8, 2.0],
        "priRange": [10.0, 20.0],
        "priFeature": "固定",
        "scanType": "扇扫",
        "workMode": "搜索",
        "priority": 4,
        "description": "外部先验",
    })
    assert resp.status_code == 201, resp.text
    payload = resp.json()
    assert payload["item"]["emitter_name"] == "目标雷达A"
    assert payload["item"]["frequency_range_MHz"] == "8500,8700"
    assert payload["item"]["pri_range_us"] == "10,20"
    assert payload["item"]["pri_feature"] == "固定"
