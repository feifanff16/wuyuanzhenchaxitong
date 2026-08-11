import axios from 'axios'
import { ElMessage } from 'element-plus'
import router from '@/router'
import { getAuthTabId, getStoredAccessToken, clearStoredAuthTokens } from '@/utils/auth-session'

const client = axios.create({
  baseURL: '/api',
  timeout: 30000,
  withCredentials: true,  // 自动携带 httpOnly Cookie
})

client.interceptors.request.use((config) => {
  const headers = config.headers || {}
  const tabId = getAuthTabId()
  if (tabId) {
    ;(headers as any)['X-Auth-Tab'] = tabId
  }
  const accessToken = getStoredAccessToken()
  if (accessToken) {
    ;(headers as any).Authorization = `Bearer ${accessToken}`
  }
  config.headers = headers
  return config
})

// 响应拦截器：统一错误处理
client.interceptors.response.use(
  (res) => res,
  async (error) => {
    const status = error.response?.status
    if (status === 401) {
      // /auth/me 失败由路由守卫处理，不在此拦截
      if (
        error.config?.url?.includes('/auth/me') ||
        error.config?.url?.includes('/auth/refresh') ||
        error.config?.url?.includes('/auth/login') ||
        error.config?.url?.includes('/auth/public-key') ||
        error.config?.url?.includes('/auth/logout')
      ) {
        return Promise.reject(error)
      }
      // 尝试用 Cookie 中的 refresh_token 刷新
      if (!error.config._retried) {
        error.config._retried = true
        try {
          const { authApi } = await import('@/api/auth')
          await authApi.refresh()
          // 刷新成功，重试原请求
          return client(error.config)
        } catch {
          // 刷新失败：清 store 状态 + 清路由缓存 + 跳登录
          const { useAppStore } = await import('@/stores/app')
          const { clearAuthCache } = await import('@/router')
          useAppStore().currentUser = null
          clearStoredAuthTokens()
          clearAuthCache()
          router.push('/login')
        }
      } else {
        router.push('/login')
      }
    } else if (status === 403) {
      // 优先使用后端返回的具体原因，没有时再用兜底文案
      const detail = error.response?.data?.detail
      ElMessage.error(typeof detail === 'string' && detail ? detail : '权限不足')
    } else if (status === 500) {
      // 服务端返回 {"detail": "...(编号 xxx)", "request_id": "xxx"}，
      // 优先显示真实原因（含 request_id 便于上报）；拿不到时才用兜底文案。
      const detail = error.response?.data?.detail
      ElMessage.error(typeof detail === 'string' && detail ? detail : '服务端内部错误，请稍后重试')
    }
    return Promise.reject(error)
  }
)

export default client
