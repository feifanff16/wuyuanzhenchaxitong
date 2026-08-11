from __future__ import annotations

from datetime import datetime, timedelta, timezone


def test_reanalysis_claim_updates_task_time_and_state(db_session):
    from app.api.analysis import _claim_task_for_analysis
    from app.models.task import Task

    old_time = datetime.now(timezone.utc) - timedelta(days=1)
    task = Task(
        task_id="TASK_HISTORY_RECALL",
        task_name="历史回溯重分析",
        task_time=old_time,
        status="completed",
        created_by="U_USER_A",
    )
    db_session.add(task)
    db_session.commit()

    assert _claim_task_for_analysis(db_session, task.task_id, '{"percent": 5}') is True
    db_session.commit()
    db_session.refresh(task)

    assert task.task_time.replace(tzinfo=timezone.utc) > old_time
    assert task.status == "preprocessing"
