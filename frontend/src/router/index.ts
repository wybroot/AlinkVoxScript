import { createRouter, createWebHistory } from 'vue-router'
export { guardRoute } from './guard'
import LoginView from '../views/LoginView.vue'
import WorkbenchView from '../views/WorkbenchView.vue'
import TranscriptView from '../views/TranscriptView.vue'
import ChangePasswordView from '../views/ChangePasswordView.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: WorkbenchView },
    { path: '/admin', component: () => import('../views/AdminView.vue') },
    {
      path: '/live/:id/view',
      component: () => import('../views/LiveViewerView.vue'),
    },
    { path: '/live/:id', component: () => import('../views/LiveHostView.vue') },
    { path: '/transcripts/:id', component: TranscriptView },
    { path: '/login', component: LoginView },
    { path: '/change-password', component: ChangePasswordView },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})
