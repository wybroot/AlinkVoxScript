<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { localTarget } from '../router/guard'
import { NButton, NForm, NFormItem, NInput, useMessage } from 'naive-ui'
import AuthLayout from '../components/AuthLayout.vue'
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
const firstLogin = !!auth.session?.user.must_change_password
const toast = useMessage()
async function submit() {
  if (busy.value) return
  if (oldPassword.value === password.value) {
    error.value = '新密码不能与原密码相同。'
    return
  }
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
    if (!auth.session) return
    auth.setSession({
      ...auth.session,
      user: { ...auth.session.user, must_change_password: false },
    })
    toast.success('密码已修改')
    if (firstLogin) {
      const { data } = await api.get<User>('/auth/me')
      if (auth.session) auth.setSession({ ...auth.session, user: data })
    }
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
  <AuthLayout>
    <h1>{{ firstLogin ? '首次登录 · 修改密码' : '修改密码' }}</h1>
    <p v-if="firstLogin" class="muted">
      设置你自己的密码后，即可进入工作台。密码至少 8 个字符。
    </p>
    <p v-else class="muted">
      新密码至少 8 个字符。修改成功后，其他登录会话将退出。
    </p>
    <NForm @submit.prevent="submit">
      <NFormItem :label="firstLogin ? '初始密码' : '当前密码'"
        ><NInput
          v-model:value="oldPassword"
          show-password-on="click"
          type="password"
          :input-props="{
            'aria-label': firstLogin ? '初始密码' : '当前密码',
            autocomplete: 'current-password',
          }"
      /></NFormItem>
      <NFormItem label="新密码"
        ><NInput
          v-model:value="password"
          show-password-on="click"
          type="password"
          :input-props="{
            'aria-label': '新密码',
            autocomplete: 'new-password',
          }"
      /></NFormItem>
      <NFormItem label="确认新密码"
        ><NInput
          v-model:value="confirmation"
          show-password-on="click"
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
        >{{ firstLogin ? '保存密码并进入' : '保存密码' }}</NButton
      >
      <NButton
        v-if="!firstLogin"
        quaternary
        :disabled="busy"
        @click="router.replace(localTarget(route.query.redirect))"
        >取消</NButton
      >
    </NForm>
  </AuthLayout>
</template>
