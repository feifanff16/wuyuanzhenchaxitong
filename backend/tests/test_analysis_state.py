from __future__ import annotations

import json

from app.api.analysis import _read_steps, _set_steps
from app.models.task import Task


def test_setting_analysis_steps_does_not_overwrite_description():
    task = Task(
        task_id="TASK_STATE_TEST",
        task_name="状态隔离测试",
        description="海区侦察任务说明",
        created_by="U_USER_A",
    )

    _set_steps(task, {"sorting": "running"}, "sorting", 45)

    assert task.description == "海区侦察任务说明"
    assert json.loads(task.analysis_state)["percent"] == 45
    assert _read_steps(task)["current_step"] == "sorting"


def test_empty_analysis_state_does_not_parse_description():
    task = Task(
        task_id="TASK_LEGACY_DESCRIPTION",
        task_name="旧任务说明测试",
        description='{"percent": 99, "steps": [{"name": "sorting"}]}',
        created_by="U_USER_A",
    )

    assert _read_steps(task) == {"current_step": None, "percent": 0, "steps": []}

