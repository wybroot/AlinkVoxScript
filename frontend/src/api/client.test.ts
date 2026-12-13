import { describe, it, expect, vi } from 'vitest'
import MockAdapter from 'axios-mock-adapter'
import axios from 'axios'
import { createApi, type AuthState } from './client'
import type { AuthSession } from '../stores/auth'

const initial: AuthSession = {
  access_token: 'old',
  refresh_token: 'refresh',
  user: {
    id: '1',
    username: 'user',
    display_name: '用户',
    role: 'user',
    must_change_password: false,
  },
}
function state(): AuthState {
  return {
    session: initial,
    setSession(value) {
      this.session = value
    },
    clear() {
      this.session = null
    },
  }
}
describe('API 身份拦截器', () => {
  it('续期遇到网络错误保留会话，不把改密时的原密码错误当作过期', async () => {
    const tokens = new MockAdapter(axios)
    tokens.onPost('/auth/refresh').networkError()
    const auth = state(),
      expired = vi.fn(),
      api = createApi(auth, expired)
    const requests = new MockAdapter(api)
    requests.onGet('/data').reply(401)
    requests
      .onPost('/auth/change-password')
      .reply(401, { code: 'AUTH_INVALID_CREDENTIALS' })
    await expect(api.get('/data')).rejects.toBeDefined()
    await expect(api.post('/auth/change-password')).rejects.toBeDefined()
    expect(tokens.history.post).toHaveLength(1)
    expect(expired).not.toHaveBeenCalled()
    expect(auth.session).toEqual(initial)
    tokens.restore()
  })
  it('旧会话的续期失败不注销新账号或重放旧写请求', async () => {
    const tokens = new MockAdapter(axios)
    const auth = state(),
      expired = vi.fn(),
      api = createApi(auth, expired)
    const requests = new MockAdapter(api)
    requests.onPut('/data').reply(401)
    tokens.onPost('/auth/refresh').reply(() => {
      auth.setSession({
        ...initial,
        refresh_token: 'switched',
        user: { ...initial.user, id: 'other' },
      })
      return [401, {}]
    })
    await expect(api.put('/data')).rejects.toBeDefined()
    expect(requests.history.put).toHaveLength(1)
    expect(auth.session?.user.id).toBe('other')
    expect(expired).not.toHaveBeenCalled()
    tokens.restore()
  })
  it('并发 401 仅刷新一次并重试原请求', async () => {
    const auth = state()
    const expired = vi.fn()
    // tokenApi uses a separate instance; intercept its adapter through defaults.
    const tokenMock = new MockAdapter(axios)
    tokenMock
      .onPost('/auth/refresh')
      .reply(200, { access_token: 'new', refresh_token: 'rotated' })
    const api = createApi(auth, expired)
    const mock = new MockAdapter(api)
    mock
      .onGet('/records')
      .reply((config) =>
        config.headers?.Authorization === 'Bearer new' ? [200, []] : [401, {}],
      )
    const responses = await Promise.all([
      api.get('/records'),
      api.get('/records'),
    ])
    expect(responses.map((r) => r.status)).toEqual([200, 200])
    expect(tokenMock.history.post).toHaveLength(1)
    expect(auth.session?.refresh_token).toBe('rotated')
    expect(expired).not.toHaveBeenCalled()
    tokenMock.restore()
  })
  it('刷新失败清除登录状态，登录请求自身不刷新', async () => {
    const tokenMock = new MockAdapter(axios)
    tokenMock.onPost('/auth/refresh').reply(401)
    const auth = state()
    const expired = vi.fn()
    const api = createApi(auth, expired)
    const mock = new MockAdapter(api)
    mock.onPost('/auth/login').reply(401)
    await expect(api.post('/auth/login')).rejects.toBeDefined()
    expect(expired).not.toHaveBeenCalled()
    mock.onGet('/records').reply(401)
    await expect(api.get('/records')).rejects.toBeDefined()
    expect(auth.session).toBeNull()
    expect(expired).toHaveBeenCalledOnce()
    tokenMock.restore()
  })
})
