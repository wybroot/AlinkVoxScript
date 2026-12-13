import axios, { type InternalAxiosRequestConfig } from 'axios'
import type { AuthSession } from '../stores/auth'
import { withRefreshLock } from './refreshLock'

type RetryConfig = InternalAxiosRequestConfig & {
  retried?: boolean
  account?: string
}
export interface AuthState {
  session: AuthSession | null
  storedSession?(): AuthSession | null
  setSession(value: AuthSession): void
  clear(): void
}

export function createApi(auth: AuthState, onExpired: () => void) {
  const api = axios.create({ baseURL: '/api', timeout: 15000 })
  const tokenApi = axios.create({ baseURL: '/api', timeout: 15000 })
  let refreshing: Promise<void> | null = null
  async function refresh(original: AuthSession) {
    const latest = () =>
      auth.storedSession ? auth.storedSession() : auth.session
    const saved = latest()
    if (
      !saved ||
      saved.user.id !== original.user.id ||
      auth.session?.user.id !== original.user.id
    )
      throw new Error('登录状态已变更')
    if (saved.refresh_token !== original.refresh_token) {
      auth.session = saved
      return
    }
    try {
      const { data } = await tokenApi.post<AuthSession>('/auth/refresh', {
        refresh_token: original.refresh_token,
      })
      if (
        auth.session?.refresh_token !== original.refresh_token ||
        latest()?.refresh_token !== original.refresh_token
      )
        throw new Error('登录状态已变更')
      auth.setSession({
        ...original,
        ...data,
        user: data.user || auth.session.user,
      })
    } catch (error) {
      if (
        axios.isAxiosError(error) &&
        [401, 403].includes(error.response?.status ?? 0) &&
        auth.session?.refresh_token === original.refresh_token &&
        latest()?.refresh_token === original.refresh_token
      ) {
        auth.clear()
        onExpired()
      }
      throw error
    }
  }
  api.interceptors.request.use((config: RetryConfig) => {
    if (config.retried && config.account !== auth.session?.user.id)
      throw new Error('登录状态已变更')
    config.account = auth.session?.user.id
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
      if (
        !config ||
        !auth.session ||
        config.account !== auth.session.user.id ||
        config.retried ||
        ['/auth/login', '/auth/logout', '/auth/refresh'].includes(
          config.url ?? '',
        ) ||
        error.response.data?.code === 'AUTH_INVALID_CREDENTIALS'
      )
        throw error
      config.retried = true
      if (
        config.headers.Authorization !==
        'Bearer ' + auth.session.access_token
      )
        return api.request(config)
      if (!refreshing) {
        const originalSession = auth.session
        refreshing = withRefreshLock(() => refresh(originalSession)).finally(
          () => {
            refreshing = null
          },
        )
      }
      await refreshing
      return api.request(config)
    },
  )
  return api
}
