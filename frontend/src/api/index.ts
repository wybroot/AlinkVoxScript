import { useRouter } from 'vue-router'
import { nextTick } from 'vue'
import { createApi } from './client'
import { useAuthStore } from '../stores/auth'
import type { AxiosInstance } from 'axios'

const clients = new WeakMap<object, AxiosInstance>()
export function useApi() {
  const auth = useAuthStore()
  const router = useRouter()
  let api = clients.get(auth)
  if (!api) {
    api = createApi(auth, async () => {
      await nextTick()
      void router.replace({
        path: '/login',
        query: { redirect: router.currentRoute.value.fullPath },
      })
    })
    clients.set(auth, api)
  }
  return api
}
