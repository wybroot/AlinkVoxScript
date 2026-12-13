<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { localTarget } from '../router/guard'
import { NButton, NForm, NFormItem, NInput } from 'naive-ui'
import { ArrowRight, UserRound, LockKeyhole } from '@lucide/vue'
import AuthLayout from '../components/AuthLayout.vue'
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
  if (busy.value || !username.value || !password.value) return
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
  <AuthLayout>
    <h1>欢迎回来</h1>
    <p>登录声笺语音转写工作台</p>
    <NForm @submit.prevent="login">
      <NFormItem label="用户名"
        ><NInput
          v-model:value="username"
          placeholder="请输入用户名"
          :input-props="{ autocomplete: 'username', 'aria-label': '用户名' }"
          ><template #prefix><UserRound :size="18" /></template></NInput
      ></NFormItem>
      <NFormItem label="密码"
        ><NInput
          v-model:value="password"
          type="password"
          placeholder="请输入密码"
          show-password-on="click"
          :input-props="{
            autocomplete: 'current-password',
            'aria-label': '密码',
          }"
          ><template #prefix><LockKeyhole :size="18" /></template></NInput
      ></NFormItem>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <NButton
        attr-type="submit"
        type="primary"
        :loading="busy"
        :disabled="!username || !password"
        >登录<ArrowRight :size="18"
      /></NButton>
    </NForm>
  </AuthLayout>
</template>
