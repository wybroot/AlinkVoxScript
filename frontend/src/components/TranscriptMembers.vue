<script setup lang="ts">
import { ref } from 'vue'
import { NButton, NModal, NPopconfirm } from 'naive-ui'
import { Users, UserMinus } from '@lucide/vue'
import { useApi } from '../api'
import { errorMessage } from '../api/errors'
const props = defineProps<{ id: string }>()
type Permission = 'view' | 'edit'
interface Member {
  user_id: string
  username: string
  display_name: string
  permission: Permission
}
const api = useApi(),
  path = '/transcripts/' + props.id + '/members'
const open = ref(false),
  busy = ref(false),
  error = ref(''),
  username = ref(''),
  permission = ref<Permission>('view'),
  members = ref<Member[]>([])
async function update(change?: () => Promise<unknown>) {
  busy.value = true
  error.value = ''
  try {
    await change?.()
    members.value = (await api.get<Member[]>(path)).data
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
function show() {
  open.value = true
  username.value = ''
  members.value = []
  permission.value = 'view'
  void update()
}
async function invite() {
  const { data } = await api.get(path + '/lookup', {
    params: { username: username.value.trim() },
  })
  if (members.value.some((m) => m.user_id === data.user_id)) {
    error.value = '此用户已经是成员。'
    return
  }
  await api.post(path, { user_id: data.user_id, permission: permission.value })
  username.value = ''
  permission.value = 'view'
}
function change(member: Member, e: Event) {
  const input = e.target as HTMLSelectElement
  const next = input.value
  input.value = member.permission
  void update(() =>
    api.patch(path + '/' + member.user_id, { permission: next }),
  )
}
</script>
<template>
  <NButton size="small" @click="show"
    ><template #icon><Users :size="16" /></template>管理成员</NButton
  >
  <NModal
    v-model:show="open"
    preset="card"
    title="管理成员"
    :style="{ width: 'min(510px, 96%)' }"
    :mask-closable="!busy"
  >
    <form @submit.prevent="update(invite)">
      <input
        v-model="username"
        aria-label="成员用户名"
        placeholder="用户名"
        maxlength="64"
        :disabled="busy"
      />
      <select v-model="permission" aria-label="新成员权限" :disabled="busy">
        <option value="view">只读</option>
        <option value="edit">可编辑</option>
      </select>
      <NButton
        type="primary"
        attr-type="submit"
        :disabled="busy || !username.trim()"
        >添加</NButton
      >
    </form>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <p v-if="!members.length && !error" class="muted">
      {{ busy ? '正在加载…' : '仅自己可见' }}
    </p>
    <div v-for="member in members" :key="member.user_id" class="member">
      <span
        >{{ member.display_name }}<small>@{{ member.username }}</small></span
      >
      <select
        :aria-label="member.username + ' 的权限'"
        :value="member.permission"
        :disabled="busy"
        @change="change(member, $event)"
      >
        <option value="view">只读</option>
        <option value="edit">可编辑</option>
      </select>
      <NPopconfirm
        positive-text="移除"
        negative-text="取消"
        @positive-click="update(() => api.delete(path + '/' + member.user_id))"
      >
        <template #trigger
          ><NButton
            quaternary
            :disabled="busy"
            title="移除成员"
            aria-label="移除成员"
            ><UserMinus :size="17" /></NButton></template
        >确认移除 {{ member.display_name }}？
      </NPopconfirm>
    </div>
  </NModal>
</template>
<style scoped>
form,
.member {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}
form {
  padding-bottom: 16px;
}
input,
select {
  font: inherit;
  color: #243e4a;
  border: 1px solid #c6d5d8;
  border-radius: 5px;
  background: white;
  padding: 7px;
}
input,
.member span {
  flex: 1;
  min-width: 84px;
  overflow-wrap: anywhere;
}
.member {
  border-top: 1px solid #e3eaeb;
  padding: 12px 0;
}
small {
  display: block;
  color: #627980;
}
</style>
