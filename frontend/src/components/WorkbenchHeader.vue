<script setup lang="ts">
import { useRouter } from 'vue-router'
import { NButton, NModal, NRadioGroup, NRadio, useMessage } from 'naive-ui'
import { Settings2, KeyRound, LogOut, ShieldCheck } from '@lucide/vue'
import VoxBrand from './VoxBrand.vue'
import { errorMessage } from '../api/errors'
import { ref } from 'vue'
import { useAuthStore } from '../stores/auth'
import { useTranscriptsStore } from '../stores/transcripts'
import { useApi } from '../api'
const auth = useAuthStore(),
  records = useTranscriptsStore(),
  router = useRouter(),
  api = useApi()
const busy = ref(false)
const toast = useMessage()
const show = ref(false),
  saving = ref(false)
const trigger = ref('default'),
  fallback = ref('manual')
const url = '/me/summary-preference'
async function preferences(save = false) {
  if (saving.value) return
  saving.value = true
  try {
    if (save) {
      await api.put(url, {
        trigger: trigger.value === 'default' ? null : trigger.value,
      })
      show.value = false
      toast.success('个人偏好已保存')
    } else {
      const { data } = await api.get(url)
      trigger.value = data.trigger ?? 'default'
      fallback.value = data.default
      show.value = true
    }
  } catch (e) {
    toast.error(errorMessage(e))
  } finally {
    saving.value = false
  }
}
const props = defineProps<{ beforeLogout?: () => boolean }>()
async function logout() {
  if (props.beforeLogout && !props.beforeLogout()) return
  busy.value = true
  const account = auth.session?.user.id
  try {
    await api.post('/auth/logout', {
      refresh_token: auth.session?.refresh_token,
    })
  } catch {
    /* Clear local access even when the connection has been lost. */
  } finally {
    if (account === auth.storedSession()?.user.id) auth.clear()
    else auth.session = null
    records.clear()
    busy.value = false
    await router.replace('/login')
  }
}
</script>
<template>
  <header class="workbench-header">
    <RouterLink to="/" class="brand"><VoxBrand /></RouterLink>
    <div class="account">
      <RouterLink
        v-if="auth.session?.user.role === 'admin' && $route.path !== '/admin'"
        to="/admin"
        title="管理后台"
        aria-label="管理后台"
        ><ShieldCheck :size="17" /><span>管理后台</span></RouterLink
      >
      <span class="identity"
        ><b>{{ auth.session?.user.display_name?.slice(0, 1) }}</b
        >{{ auth.session?.user.display_name }}</span
      >
      <NButton
        quaternary
        circle
        title="个人偏好"
        aria-label="个人偏好"
        :loading="saving && !show"
        @click="preferences()"
        ><Settings2 :size="18"
      /></NButton>
      <NButton
        quaternary
        circle
        title="退出登录"
        aria-label="退出登录"
        :loading="busy"
        @click="logout"
        ><LogOut :size="18"
      /></NButton>
    </div>
  </header>
  <NModal
    v-model:show="show"
    preset="card"
    title="个人偏好"
    style="width: min(420px, 94vw)"
    :mask-closable="!saving"
    :closable="!saving"
    :close-on-esc="!saving"
  >
    <p>我的转写完成后</p>
    <NRadioGroup
      v-model:value="trigger"
      aria-label="摘要生成方式"
      :disabled="saving"
      style="display: grid; gap: 12px"
    >
      <NRadio value="default"
        >跟随系统（{{ fallback === 'auto' ? '自动生成' : '手动生成' }}）</NRadio
      >
      <NRadio value="manual">手动生成摘要</NRadio>
      <NRadio value="auto">自动生成会议纪要</NRadio>
    </NRadioGroup>
    <template #footer>
      <div class="actions">
        <NButton
          :disabled="saving"
          @click="
            router.push({
              path: '/change-password',
              query: { redirect: $route.fullPath },
            })
          "
        >
          <template #icon><KeyRound /></template>修改密码
        </NButton>
        <NButton type="primary" :loading="saving" @click="preferences(true)"
          >保存偏好</NButton
        >
      </div>
    </template>
  </NModal>
</template>
<style scoped>
.workbench-header,
.account {
  flex-wrap: wrap;
}
.account {
  min-width: 0;
  gap: 8px;
}
.account a,
.identity {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 14px;
  color: #435963;
}
.account a {
  padding: 7px 14px 7px 6px;
  border-right: 1px solid #e2e9ed;
  margin-right: 6px;
}
.identity {
  max-width: 180px;
  overflow-wrap: anywhere;
}
.identity b {
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  flex: none;
  background: #d9f1ee;
  color: #076b75;
  border-radius: 50%;
}
@media (max-width: 650px) {
  .account a span,
  .identity {
    display: none;
  }
  .account a {
    padding-right: 9px;
    margin: 0;
  }
  .account {
    gap: 3px;
  }
}
</style>
