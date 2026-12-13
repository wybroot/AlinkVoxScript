<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { localTarget } from '../router/guard'
import { NButton, NCard, NForm, NFormItem, NInput } from 'naive-ui'
import { useApi } from '../api'
import { errorMessage } from '../api/errors'
import { useAuthStore, type User } from '../stores/auth'
const auth = useAuthStore(),
  route = useRoute(),
  api = useApi(),
  router = useRouter()
const oldPassword = ref(''),
  password = ref(''),
  confirmation = ref(''),
  busy = ref(false),
  error = ref('')
async function submit() {
  if (password.value !== confirmation.value) {
    error.value = '两次输入的新密码不一致。'
    return
  }
  if (new TextEncoder().encode(password.value).length > 72) {
    error.value = '新密码不能超过 72 字节。'
    return
  }
  busy.value = true
  error.value = ''
  try {
    await api.post('/auth/change-password', {
      old_password: oldPassword.value,
      new_password: password.value,
    })
    const { data } = await api.get<User>('/auth/me')
    if (auth.session) auth.setSession({ ...auth.session, user: data })
    await router.replace(localTarget(route.query.redirect))
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = false
    oldPassword.value = ''
    password.value = ''
    confirmation.value = ''
  }
}
</script>
<template>
  <main class="auth-page">
    <NCard title="首次登录 · 修改密码">
      <p class="muted">
        设置你自己的密码后，即可进入工作台。密码至少 8 个字符。
      </p>
      <NForm @submit.prevent="submit">
        <NFormItem label="初始密码"
          ><NInput
            v-model:value="oldPassword"
            type="password"
            :input-props="{
              'aria-label': '初始密码',
              autocomplete: 'current-password',
            }"
        /></NFormItem>
        <NFormItem label="新密码"
          ><NInput
            v-model:value="password"
            type="password"
            :input-props="{
              'aria-label': '新密码',
              autocomplete: 'new-password',
            }"
        /></NFormItem>
        <NFormItem label="确认新密码"
          ><NInput
            v-model:value="confirmation"
            type="password"
            :input-props="{
              'aria-label': '确认新密码',
              autocomplete: 'new-password',
            }"
        /></NFormItem>
        <p v-if="error" role="alert" class="error">{{ error }}</p>
        <NButton
          attr-type="submit"
          type="primary"
          :loading="busy"
          :disabled="!oldPassword || password.length < 8 || !confirmation"
          >保存密码并进入</NButton
        >
      </NForm>
    </NCard>
  </main>
</template>
