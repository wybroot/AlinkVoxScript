import { createApp, nextTick } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import { router, guardRoute } from './router'
import { useAuthStore } from './stores/auth'

const app = createApp(App)
app.use(createPinia())
const auth = useAuthStore()
auth.restore()
window.addEventListener('storage', (event) => {
  if ((event.key !== 'auth' && event.key !== null) || !auth.session) return
  const saved = auth.storedSession()
  if (saved?.user.id === auth.session.user.id) {
    const wasForced = auth.session.user.must_change_password
    auth.session = saved
    if (
      wasForced &&
      !saved.user.must_change_password &&
      router.currentRoute.value.path === '/change-password'
    )
      void router.replace('/')
  } else {
    // Drop this tab's data without clearing another user's new login.
    auth.session = null
    void nextTick(() => router.replace('/login'))
  }
})
router.beforeEach((to) => guardRoute(to, auth.session))
app.use(router)
app.mount('#app')
