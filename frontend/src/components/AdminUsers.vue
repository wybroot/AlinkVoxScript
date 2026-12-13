<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { NButton, NModal, NPagination, NPopconfirm, NTag } from 'naive-ui'
import { UserPlus, Search, KeyRound, Pencil, Save } from '@lucide/vue'
import { useAuthStore } from '../stores/auth'
import { useApi } from '../api'
import { errorMessage } from '../api/errors'
type Account = {
  id: string
  username: string
  display_name: string
  role: string
  status: string
  must_change_password?: boolean
  last_login_at?: string | null
}
const api = useApi(),
  auth = useAuthStore(),
  path = '/admin/users'
const q = ref(''),
  status = ref(''),
  page = ref(1),
  total = ref(0),
  items = ref<Account[]>([]),
  error = ref(''),
  busy = ref(false),
  draft = ref<Account>(),
  secret = ref('')
async function act(fn: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await fn()
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
async function load(p = 1) {
  const { data } = await api.get(path, {
    params: { page: p, q: q.value, status: status.value || undefined },
  })
  page.value = p
  items.value = data.items
  total.value = data.total
}
function search(p = 1) {
  return act(() => load(p))
}
onMounted(() => search())
function edit(row?: Account) {
  error.value = ''
  draft.value = row
    ? { ...row }
    : { id: '', username: '', display_name: '', status: 'active', role: 'user' }
}
function save() {
  return act(async () => {
    if (!draft.value) return
    const { id, username, display_name, role, status: state } = draft.value
    if (id)
      await api.patch(`${path}/${id}`, { display_name, role, status: state })
    else
      secret.value = (
        await api.post(path, { username, display_name, role })
      ).data.initial_password
    draft.value = undefined
    await load(id ? page.value : 1)
  })
}
function reset(id: string) {
  return act(async () => {
    secret.value = (
      await api.post(`${path}/${id}/reset-password`)
    ).data.initial_password
    const changed = items.value.find((row) => row.id === id)
    if (changed) changed.must_change_password = true
  })
}
</script>
<template>
  <div class="admin-pane">
    <form class="admin-bar" @submit.prevent="search()">
      <input
        v-model.trim="q"
        aria-label="搜索用户"
        placeholder="用户名或显示名称"
        maxlength="64"
      />
      <select v-model="status" aria-label="账号状态">
        <option value="">全部状态</option>
        <option value="active">正常</option>
        <option value="disabled">禁用</option>
      </select>
      <NButton attr-type="submit" :loading="busy"
        ><template #icon><Search /></template>查询</NButton
      >
      <NButton type="primary" :disabled="busy" @click="edit()"
        ><template #icon><UserPlus /></template>新增用户</NButton
      >
    </form>
    <p v-if="error && !draft" role="alert">{{ error }}</p>
    <p v-if="!items.length && !error">
      {{ busy ? '正在加载…' : '没有匹配的用户' }}
    </p>
    <div v-for="u in items" :key="u.id" class="admin-row">
      <div>
        <strong>{{ u.display_name }}</strong><small
          >{{ u.username }} ·
          {{ u.role === 'admin' ? '管理员' : '普通用户' }}</small
        >
        <small
          >{{
            u.last_login_at
              ? '上次登录 ' + new Date(u.last_login_at).toLocaleString()
              : '尚未登录'
          }}{{ u.must_change_password ? ' · 待改密' : '' }}</small
        >
      </div>
      <NTag
        size="small"
        :type="u.status === 'active' ? 'success' : 'default'"
        >{{ u.status === 'active' ? '正常' : '已禁用' }}</NTag
      >
      <NButton size="small" :disabled="busy" @click="edit(u)"
        ><template #icon><Pencil /></template>编辑</NButton
      >
      <NPopconfirm
        v-if="u.id !== auth.session?.user.id"
        @positive-click="reset(u.id)"
        ><template #trigger
          ><NButton size="small" :disabled="busy"
            ><template #icon><KeyRound /></template>重置密码</NButton
          ></template
        >重置 {{ u.username }} 的密码并注销其会话？</NPopconfirm
      >
    </div>
    <NPagination
      v-if="total > 20"
      :page="page"
      :item-count="total"
      :page-size="20"
      :page-slot="5"
      :disabled="busy"
      @update:page="search"
    />
    <NModal
      :show="!!draft"
      preset="card"
      :title="draft?.id ? '编辑用户' : '新增用户'"
      style="width: min(92vw, 420px)"
      :mask-closable="!busy"
      @close="draft = undefined"
      @update:show="draft = undefined"
    >
      <form
        v-if="draft"
        class="admin-pane"
        style="display: grid; gap: 14px"
        @submit.prevent="save"
      >
        <label
          >用户名<input
            v-model.trim="draft.username"
            required
            maxlength="64"
            :disabled="!!draft.id" /></label
        ><label
          >显示名称<input
            v-model.trim="draft.display_name"
            required
            maxlength="64"
        /></label>
        <label
          >角色<select
            v-model="draft.role"
            :disabled="draft.id === auth.session?.user.id"
          >
            <option value="user">普通用户</option>
            <option value="admin">管理员</option>
          </select></label
        >
        <label v-if="draft.id"
          >状态<select
            v-model="draft.status"
            :disabled="draft.id === auth.session?.user.id"
          >
            <option value="active">正常</option>
            <option value="disabled">禁用</option>
          </select></label
        >
        <p v-if="error" role="alert">{{ error }}</p>
        <NButton type="primary" attr-type="submit" :loading="busy"
          ><template #icon><Save /></template>保存</NButton
        >
      </form></NModal
    >
    <NModal
      :show="!!secret"
      preset="card"
      title="临时密码"
      style="width: min(92vw, 420px)"
      :mask-closable="false"
      @update:show="secret = ''"
    >
      <p>仅显示一次，首次登录需修改密码。</p>
      <code style="user-select: all">{{ secret }}</code></NModal
    >
  </div>
</template>
