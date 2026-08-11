import { ElMessage } from 'element-plus'

/**
 * 统一 API 错误处理：提取服务端错误详情并弹出提示。
 * @param error 捕获的异常对象（通常是 axios error）
 * @param fallbackMsg 无法提取详情时的兜底文案
 */
export function handleApiError(error: unknown, fallbackMsg: string): void {
  const detail = (error as any)?.response?.data?.detail
  const msg = typeof detail === 'string' ? detail : fallbackMsg
  ElMessage.error(msg)
}

/**
 * 包装异步函数，自动处理错误。
 * 用法：await withErrorToast(() => fetchData(), '加载数据失败')
 */
export async function withErrorToast<T>(
  fn: () => Promise<T>,
  fallbackMsg: string,
): Promise<T | undefined> {
  try {
    return await fn()
  } catch (e) {
    handleApiError(e, fallbackMsg)
    return undefined
  }
}
