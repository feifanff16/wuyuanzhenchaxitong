import { defineStore } from 'pinia'
import { ref } from 'vue'
import { authApi } from '@/api/auth'
import type { UserInfo } from '@/types'

export const useAppStore = defineStore('app', () => {
  const currentUser = ref<UserInfo | null>(null)
  const currentTaskId = ref<string | null>(localStorage.getItem('current_task_id'))

  async function login(username: string, password: string) {
    const { data } = await authApi.login(username, password)
    currentUser.value = data.user
    return data
  }

  async function fetchUser() {
    try {
      const { data } = await authApi.me()
      currentUser.value = data
    } catch {
      // 未登录或 token 过期，路由守卫会处理重定向
      currentUser.value = null
    }
  }

  function setCurrentTask(taskId: string) {
    currentTaskId.value = taskId
    localStorage.setItem('current_task_id', taskId)
  }

  function clearCurrentTask() {
    currentTaskId.value = null
    localStorage.removeItem('current_task_id')
  }

  async function logout() {
    try {
      await authApi.logout()
    } catch {
      // 即使服务端登出失败，也要清除本地状态
    }
    currentUser.value = null
    currentTaskId.value = null
    const { clearAuthCache } = await import('@/router')
    clearAuthCache()
    localStorage.removeItem('current_task_id')
  }

  return { currentUser, currentTaskId, login, fetchUser, setCurrentTask, clearCurrentTask, logout }
})
