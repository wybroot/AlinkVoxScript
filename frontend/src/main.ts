import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import { router, guardRoute } from './router'
import { useAuthStore } from './stores/auth'

const app = createApp(App)
app.use(createPinia())
const auth = useAuthStore()
auth.restore()
router.beforeEach((to) => guardRoute(to, auth.session))
app.use(router)
app.mount('#app')
