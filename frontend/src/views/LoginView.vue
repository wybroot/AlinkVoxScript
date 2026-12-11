<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NButton, NCard, NForm, NFormItem, NInput, NAlert } from 'naive-ui'
import { createApi } from '../api/client'
import { useAuthStore, type AuthSession } from '../stores/auth'

const auth = useAuthStore()
const router = useRouter()
const route = useRoute()
const api = createApi(auth, () => {
  void router.replace('/login')
})
const username = ref('')
const password = ref('')
const busy = ref(false)
const error = ref('')
async function login() {
  busy.value = true
  error.value = ''
  try {
    const { data } = await api.post<AuthSession>('/auth/login', {
      username: username.value,
      password: password.value,
    })
    auth.setSession(data)
    const target = route.query.redirect
    await router.replace(
      typeof target === 'string' &&
        target.startsWith('/') &&
        !target.startsWith('//')
        ? target
        : '/',
    )
  } catch {
    error.value = '登录未成功，请检查账号或稍后重试。'
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <main>
    <NCard title="声笺 · 登录">
      <p>团队内部语音转写工作台</p>
      <NAlert type="info">账号登录暂未开放。</NAlert>
      <NForm @submit.prevent="login">
        <NFormItem label="用户名"
          ><NInput
            v-model:value="username"
            :input-props="{ autocomplete: 'username', 'aria-label': '用户名' }"
        /></NFormItem>
        <NFormItem label="密码"
          ><NInput
            v-model:value="password"
            type="password"
            :input-props="{
              autocomplete: 'current-password',
              'aria-label': '密码',
            }"
        /></NFormItem>
        <p v-if="error" role="alert">{{ error }}</p>
        <NButton
          attr-type="submit"
          type="primary"
          :loading="busy"
          :disabled="!username || !password"
          >登录</NButton
        >
      </NForm>
    </NCard>
  </main>
</template>
