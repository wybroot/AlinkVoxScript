import type { RouteLocationNormalized } from 'vue-router'
import type { AuthSession } from '../stores/auth'

export function localTarget(value: unknown) {
  return typeof value === 'string' && /^\/(?![\\/])/.test(value) ? value : '/'
}

export function guardRoute(
  to: Pick<RouteLocationNormalized, 'path' | 'fullPath'>,
  session: AuthSession | null,
) {
  if (!session && to.path !== '/login')
    return { path: '/login', query: { redirect: to.fullPath } }
  if (session?.user.must_change_password && to.path !== '/change-password')
    return to.path === '/' || to.path === '/login'
      ? '/change-password'
      : { path: '/change-password', query: { redirect: to.fullPath } }
  if (session && to.path === '/login') return '/'
  if (to.path === '/admin' && session?.user.role !== 'admin') return '/'
  return true
}
