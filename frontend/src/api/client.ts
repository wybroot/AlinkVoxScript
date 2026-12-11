import axios, { type InternalAxiosRequestConfig } from 'axios'
import type { AuthSession } from '../stores/auth'

type RetryConfig = InternalAxiosRequestConfig & { retried?: boolean }
export interface AuthState {
  session: AuthSession | null
  setSession(value: AuthSession): void
  clear(): void
}

export function createApi(auth: AuthState, onExpired: () => void) {
  const api = axios.create({ baseURL: '/api', timeout: 15000 })
  const tokenApi = axios.create({ baseURL: '/api', timeout: 15000 })
  let refreshing: Promise<void> | null = null
  api.interceptors.request.use((config) => {
    if (auth.session)
      config.headers.Authorization = `Bearer ${auth.session.access_token}`
    return config
  })
  api.interceptors.response.use(
    (response) => response,
    async (error: unknown) => {
      if (!axios.isAxiosError(error) || error.response?.status !== 401)
        throw error
      const config = error.config as RetryConfig | undefined
      if (!config || config.url?.startsWith('/auth/')) throw error
      if (config.retried || !auth.session) {
        auth.clear()
        onExpired()
        throw error
      }
      config.retried = true
      if (!refreshing) {
        const originalSession = auth.session
        refreshing = tokenApi
          .post<AuthSession>('/auth/refresh', {
            refresh_token: originalSession.refresh_token,
          })
          .then(({ data }) => {
            // 刷新响应契约只要求双 token；沿用已登录用户。
            if (auth.session !== originalSession)
              throw new Error('登录状态已变更')
            auth.setSession({
              ...originalSession,
              ...data,
              user: data.user || originalSession.user,
            })
          })
          .catch((refreshError: unknown) => {
            auth.clear()
            onExpired()
            throw refreshError
          })
          .finally(() => {
            refreshing = null
          })
      }
      await refreshing
      return api.request(config)
    },
  )
  return api
}
