import type { RouteLocationNormalized } from 'vue-router'
import type { AuthSession } from '../stores/auth'

export function guardRoute(
  to: Pick<RouteLocationNormalized, 'path' | 'fullPath'>,
  session: AuthSession | null,
) {
  if (!session && to.path !== '/login')
    return { path: '/login', query: { redirect: to.fullPath } }
  if (session?.user.must_change_password && to.path !== '/change-password')
    return '/change-password'
  if (session && to.path === '/login') return '/'
  return true
}
