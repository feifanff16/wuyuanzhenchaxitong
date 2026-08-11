import client from './client'
import type { PaginatedResponse, TaskListItem, TaskDetail } from '@/types'

export const taskApi = {
  create(data?: Record<string, any>) {
    return client.post<TaskDetail>('/tasks', data || {})
  },
  list(params?: Record<string, any>) {
    return client.get<PaginatedResponse<TaskListItem>>('/tasks', { params })
  },
  get(taskId: string) {
    return client.get<TaskDetail>(`/tasks/${taskId}`)
  },
  update(taskId: string, data: Record<string, any>) {
    return client.put<TaskDetail>(`/tasks/${taskId}`, data)
  },
  delete(taskId: string) {
    return client.delete(`/tasks/${taskId}`)
  },
  summary() {
    return client.get<{ total: number; completed: number; analyzing: number; failed: number }>('/tasks/summary')
  },
  batchDelete(taskIds: string[]) {
    return client.post('/tasks/batch-delete', { task_ids: taskIds })
  },
}
