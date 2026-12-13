import { useRouter } from 'vue-router'
import { createApi } from './client'
import { useAuthStore } from '../stores/auth'
import type { AxiosInstance } from 'axios'

const clients = new WeakMap<object, AxiosInstance>()
export function useApi() {
  const auth = useAuthStore()
  const router = useRouter()
  let api = clients.get(auth)
  if (!api) {
    api = createApi(auth, () => {
      void router.replace('/login')
    })
    clients.set(auth, api)
  }
  return api
}
