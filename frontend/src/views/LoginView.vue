<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { localTarget } from '../router/guard'
import { NButton, NCard, NForm, NFormItem, NInput } from 'naive-ui'
import { createApi } from '../api/client'
import { errorMessage } from '../api/errors'
import { useTranscriptsStore } from '../stores/transcripts'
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
    useTranscriptsStore().clear()
    auth.setSession(data)
    await router.replace(localTarget(route.query.redirect))
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = false
    password.value = ''
  }
}
</script>
<template>
  <main class="auth-page">
    <NCard title="声笺 · 登录">
      <p>团队内部语音转写工作台</p>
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
