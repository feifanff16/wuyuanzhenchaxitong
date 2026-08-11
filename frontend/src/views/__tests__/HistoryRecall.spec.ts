import { describe, expect, it } from 'vitest'

import createTaskSource from '../CreateTaskView.vue?raw'
import historySource from '../HistoryView.vue?raw'

describe('history recall contract', () => {
  it('navigates to create task with taskId and restore=1', () => {
    expect(historySource).toContain("path: '/create-task'")
    expect(historySource).toContain("query: { taskId: row.task_id, restore: '1' }")
  })

  it('restores task metadata, statistics, preview and chart data without uploading again', () => {
    expect(createTaskSource).toContain('restoreTaskById')
    expect(createTaskSource).toContain('await taskApi.get(taskId)')
    expect(createTaskSource).toContain('await loadStats(taskId)')
    expect(createTaskSource).toContain('Promise.all([loadData(taskId), loadChartData(taskId)])')
    expect(createTaskSource).toContain('selectedFile.value = null')
    expect(createTaskSource).toContain('if (restoredTaskId.value) void restoreTaskById(restoredTaskId.value)')
  })
})
