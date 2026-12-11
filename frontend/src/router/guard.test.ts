import { expect, it } from 'vitest'
import { guardRoute } from './guard'
import type { AuthSession } from '../stores/auth'

const session: AuthSession = {
  access_token: 'a',
  refresh_token: 'r',
  user: {
    id: '1',
    username: 'u',
    display_name: '用户',
    role: 'user',
    must_change_password: false,
  },
}
it('未登录跳登录、已登录进工作台，首登必须改密', () => {
  expect(guardRoute({ path: '/', fullPath: '/' }, null)).toEqual({
    path: '/login',
    query: { redirect: '/' },
  })
  expect(guardRoute({ path: '/login', fullPath: '/login' }, null)).toBe(true)
  expect(guardRoute({ path: '/login', fullPath: '/login' }, session)).toBe('/')
  expect(guardRoute({ path: '/', fullPath: '/' }, session)).toBe(true)
  expect(
    guardRoute(
      { path: '/', fullPath: '/' },
      { ...session, user: { ...session.user, must_change_password: true } },
    ),
  ).toBe('/change-password')
})
