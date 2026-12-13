import { defineStore } from 'pinia'
import { ref } from 'vue'

export interface User {
  id: string
  username: string
  display_name: string
  role: 'admin' | 'user'
  must_change_password: boolean
}
export interface AuthSession {
  access_token: string
  refresh_token: string
  user: User
}
export const useAuthStore = defineStore('auth', () => {
  const session = ref<AuthSession | null>(null)
  function storedSession() {
    try {
      const saved = JSON.parse(
        localStorage.getItem('auth') || 'null',
      ) as AuthSession | null
      if (saved?.access_token && saved.refresh_token && saved.user) return saved
    } catch {
      localStorage.removeItem('auth')
    }
    return null
  }
  function restore() {
    session.value = storedSession()
  }
  function setSession(value: AuthSession) {
    session.value = value
    localStorage.setItem('auth', JSON.stringify(value))
  }
  function clear() {
    session.value = null
    localStorage.removeItem('auth')
  }
  return { session, restore, storedSession, setSession, clear }
})
