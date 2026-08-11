const ACCESS_TOKEN_KEY = 'pdw_access_token'
const REFRESH_TOKEN_KEY = 'pdw_refresh_token'
const TAB_ID_KEY = 'pdw_auth_tab_id'

function hasSessionStorage(): boolean {
  return typeof window !== 'undefined' && typeof window.sessionStorage !== 'undefined'
}

function randomId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `tab_${Math.random().toString(36).slice(2)}_${Date.now().toString(36)}`
}

export function getAuthTabId(): string {
  if (!hasSessionStorage()) return ''
  const existing = window.sessionStorage.getItem(TAB_ID_KEY)
  if (existing) return existing
  const id = randomId()
  window.sessionStorage.setItem(TAB_ID_KEY, id)
  return id
}

export function getStoredAccessToken(): string {
  return hasSessionStorage() ? window.sessionStorage.getItem(ACCESS_TOKEN_KEY) || '' : ''
}

export function getStoredRefreshToken(): string {
  return hasSessionStorage() ? window.sessionStorage.getItem(REFRESH_TOKEN_KEY) || '' : ''
}

export function setStoredAuthTokens(accessToken: string, refreshToken: string): void {
  if (!hasSessionStorage()) return
  window.sessionStorage.setItem(ACCESS_TOKEN_KEY, accessToken)
  window.sessionStorage.setItem(REFRESH_TOKEN_KEY, refreshToken)
  getAuthTabId()
}

export function clearStoredAuthTokens(): void {
  if (!hasSessionStorage()) return
  window.sessionStorage.removeItem(ACCESS_TOKEN_KEY)
  window.sessionStorage.removeItem(REFRESH_TOKEN_KEY)
}
