import { createRouter, createWebHistory } from 'vue-router'
export { guardRoute } from './guard'
import LoginView from '../views/LoginView.vue'
import WorkbenchView from '../views/WorkbenchView.vue'
import ChangePasswordView from '../views/ChangePasswordView.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: WorkbenchView },
    { path: '/login', component: LoginView },
    { path: '/change-password', component: ChangePasswordView },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})
