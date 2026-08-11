from __future__ import annotations


def _create_task(client, name: str) -> dict:
    response = client.post("/api/tasks", json={"task_name": name})
    assert response.status_code == 201, response.text
    return response.json()


def test_normal_user_list_only_contains_owned_tasks(user_a_client, user_b_client):
    own_task = _create_task(user_a_client, "用户 A 的任务")
    other_task = _create_task(user_b_client, "用户 B 的任务")

    response = user_a_client.get("/api/tasks")

    assert response.status_code == 200
    task_ids = {item["task_id"] for item in response.json()["data"]}
    assert own_task["task_id"] in task_ids
    assert other_task["task_id"] not in task_ids


def test_normal_user_cannot_get_another_users_task(user_a_client, user_b_client):
    other_task = _create_task(user_b_client, "用户 B 的任务")

    response = user_a_client.get(f"/api/tasks/{other_task['task_id']}")

    assert response.status_code == 403


def test_normal_user_cannot_update_another_users_task(user_a_client, user_b_client):
    other_task = _create_task(user_b_client, "用户 B 的任务")

    response = user_a_client.put(
        f"/api/tasks/{other_task['task_id']}",
        json={"task_name": "越权修改"},
    )

    assert response.status_code == 403


def test_admin_can_access_and_update_any_task(admin_client, user_b_client):
    other_task = _create_task(user_b_client, "用户 B 的任务")

    get_response = admin_client.get(f"/api/tasks/{other_task['task_id']}")
    update_response = admin_client.put(
        f"/api/tasks/{other_task['task_id']}",
        json={"task_name": "管理员修改"},
    )

    assert get_response.status_code == 200
    assert update_response.status_code == 200
    assert update_response.json()["task_name"] == "管理员修改"


def test_admin_list_contains_all_users_tasks(admin_client, user_a_client, user_b_client):
    task_a = _create_task(user_a_client, "用户 A 的任务")
    task_b = _create_task(user_b_client, "用户 B 的任务")

    response = admin_client.get("/api/tasks")

    assert response.status_code == 200
    task_ids = {item["task_id"] for item in response.json()["data"]}
    assert {task_a["task_id"], task_b["task_id"]} <= task_ids


def test_task_update_rejects_direct_status_injection(user_a_client):
    task = _create_task(user_a_client, "状态受保护的任务")

    response = user_a_client.put(
        f"/api/tasks/{task['task_id']}",
        json={"status": "completed"},
    )

    assert response.status_code == 422

