import { createRouter, createWebHistory } from 'vue-router'
export { guardRoute } from './guard'
import LoginView from '../views/LoginView.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: () => import('../views/WorkbenchView.vue') },
    { path: '/admin', component: () => import('../views/AdminView.vue') },
    {
      path: '/live/:id/view',
      name: 'live-viewer',
      component: () => import('../views/LiveViewerView.vue'),
    },
    { path: '/live/:id', component: () => import('../views/LiveHostView.vue') },
    {
      path: '/transcripts/:id',
      component: () => import('../views/TranscriptView.vue'),
    },
    { path: '/login', component: LoginView },
    {
      path: '/change-password',
      component: () => import('../views/ChangePasswordView.vue'),
    },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})
