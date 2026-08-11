import axios from 'axios'
import client from './client'
import {
  clearStoredAuthTokens,
  getAuthTabId,
  getStoredRefreshToken,
  setStoredAuthTokens,
} from '@/utils/auth-session'

function pemToArrayBuffer(pem: string): ArrayBuffer | null {
  const base64 = pem
    .replace(/-----BEGIN [^-]+-----/g, '')
    .replace(/-----END [^-]+-----/g, '')
    .replace(/\s+/g, '')
  if (!base64) return null
  const binary = atob(base64)
  const bytes = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i)
  return bytes.buffer
}

async function encryptPassword(password: string): Promise<string | null> {
  if (typeof window === 'undefined' || !window.crypto?.subtle) return null
  try {
    const { data } = await client.get('/auth/public-key')
    const pem = String(data?.public_key_pem || '')
    const keyData = pemToArrayBuffer(pem)
    if (!keyData) return null
    const publicKey = await window.crypto.subtle.importKey(
      'spki',
      keyData,
      { name: 'RSA-OAEP', hash: 'SHA-256' },
      false,
      ['encrypt'],
    )
    const encoded = new TextEncoder().encode(password)
    const encrypted = await window.crypto.subtle.encrypt({ name: 'RSA-OAEP' }, publicKey, encoded)
    const bytes = new Uint8Array(encrypted)
    let binary = ''
    bytes.forEach((byte) => { binary += String.fromCharCode(byte) })
    return btoa(binary)
  } catch {
    return null
  }
}

export const authApi = {
  async login(username: string, password: string) {
    const password_ciphertext = await encryptPassword(password)
    if (!password_ciphertext) {
      throw new Error('登录密码加密失败，请刷新页面后重试')
    }
    const payload = { username, password_ciphertext }
    const { data } = await client.post('/auth/login', payload)
    setStoredAuthTokens(data.access_token, data.refresh_token)
    return { data }
  },
  async refresh() {
    const refresh_token = getStoredRefreshToken()
    const { data } = await axios.post('/api/auth/refresh', { refresh_token }, {
      withCredentials: true,
      headers: { 'X-Auth-Tab': getAuthTabId() },
    })
    setStoredAuthTokens(data.access_token, data.refresh_token)
    return { data }
  },
  async logout() {
    try {
      return await client.post('/auth/logout')
    } finally {
      clearStoredAuthTokens()
    }
  },
  me() {
    return client.get('/auth/me')
  },
  changePassword(payload: { old_password: string; new_password: string }) {
    return client.put('/auth/password', payload)
  },
}
