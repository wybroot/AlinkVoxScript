<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { NButton, NPagination } from 'naive-ui'
import { RefreshCw, Search, ListFilter } from '@lucide/vue'
import { useApi } from '../api'
import { errorMessage } from '../api/errors'
const props = defineProps<{ kind: 'usage' | 'audit' | 'storage' }>()
type Usage = {
  key: string
  name: string
  count: number
  live_count: number
  char_count: number
  audio_ms: number
}
type Entry = {
  id: number
  created_at: string
  username: string | null
  action: string
  target_type: string
  target_id: string
  ip: string
  detail: Record<string, unknown>
}
type ObjectSize = { kind: string; size_bytes: number }
type StorageStats = {
  by_kind: (ObjectSize & { objects: number })[]
  recent_additions: (ObjectSize & { day: string })[]
  top_users: { username: string; size_bytes: number; reserved_bytes: number }[]
  quota_bytes: number
  disk: {
    used_percent: number | null
    free_bytes: number | null
    warning: boolean
  }
}
const names: Record<string, string> = {
  upload_original: '上传原件',
  playback_audio: '播放音频',
  live_recording: '实时录音',
  export: '导出文件',
  attachment: '附件',
}
const api = useApi(),
  busy = ref(false),
  error = ref(''),
  from = ref(''),
  to = ref(''),
  group = ref('day'),
  action = ref(''),
  username = ref(''),
  total = ref(0),
  page = ref(1)
const usage = ref<Usage[]>([]),
  logs = ref<Entry[]>([]),
  storage = ref<StorageStats>()
function size(n: number) {
  const i = n ? Math.min(Math.floor(Math.log(n) / Math.log(1024)), 4) : 0
  return `${+(n / 1024 ** i).toFixed(2)} ${['B', 'KiB', 'MiB', 'GiB', 'TiB'][i]}`
}
async function load(p = 1) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const dates = { from: from.value || undefined, to: to.value || undefined }
    if (props.kind === 'usage')
      usage.value = (
        await api.get('/admin/stats/usage', {
          params: { ...dates, group_by: group.value },
        })
      ).data.items
    else if (props.kind === 'storage')
      storage.value = (await api.get('/admin/storage/stats')).data
    else {
      const { data } = await api.get('/admin/audit-logs', {
        params: {
          ...dates,
          username: username.value,
          action: action.value,
          page: p,
        },
      })
      logs.value = data.items
      page.value = p
      total.value = data.total
    }
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
function filterFailures() {
  action.value = action.value === 'job.failed' ? '' : 'job.failed'
  void load()
}
onMounted(() => load())
</script>
<template>
  <div class="admin-pane">
    <form class="admin-bar" @submit.prevent="load()">
      <template v-if="kind !== 'storage'"
        ><label
          >起始日期 (UTC)<input
            v-model="from"
            type="date"
            :max="to || undefined" /></label
        ><label
          >结束日期 (UTC)<input
            v-model="to"
            type="date"
            :min="from || undefined"
        /></label>
        <select v-if="kind === 'usage'" v-model="group" aria-label="汇总维度">
          <option value="day">按日期</option>
          <option value="user">按用户</option>
          <option value="engine">按引擎</option>
        </select>
        <template v-else
          ><input
            v-model.trim="username"
            aria-label="操作人"
            placeholder="用户名"
            maxlength="64"
          /><input
            v-model.trim="action"
            aria-label="操作"
            placeholder="操作，如 auth.login"
            maxlength="64"
          />
          <NButton
            :disabled="busy"
            :type="action === 'job.failed' ? 'primary' : 'default'"
            :aria-pressed="action === 'job.failed'"
            @click="filterFailures"
          >
            <template #icon><ListFilter /></template>失败任务
          </NButton>
        </template>
        <NButton attr-type="submit" :loading="busy"
          ><template #icon><Search /></template>查询</NButton
        ></template
      >
      <NButton v-else attr-type="submit" :loading="busy"
        ><template #icon><RefreshCw /></template>刷新</NButton
      >
    </form>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-else-if="busy">正在加载…</p>
    <template v-else-if="kind === 'usage'">
      <p v-if="!usage.length">暂无用量记录</p>
      <div v-for="u in usage" :key="u.key" class="admin-row">
        <div>
          <strong>{{ u.name }}</strong><small
            >文件 {{ u.count - u.live_count }} · 实时 {{ u.live_count }}</small
          >
        </div>
        <span>{{ u.char_count.toLocaleString() }} 字</span
        ><strong>{{ u.audio_ms / 1000 }} 秒</strong>
      </div></template
    >
    <template v-else-if="kind === 'audit'">
      <p v-if="!logs.length">没有匹配的日志</p>
      <details v-for="e in logs" :key="e.id">
        <summary class="admin-row" style="cursor: pointer">
          <div>
            <strong>{{ e.action }}</strong><small
              >{{ e.username || '系统或匿名' }} ·
              {{ new Date(e.created_at).toLocaleString() }}</small
            >
          </div>
          <span v-if="e.action === 'job.failed'"
            >{{ e.detail.type }} · {{ e.detail.error }}</span
          >
          <span v-else>{{ e.target_type }} · 详情</span>
        </summary>
        <p>目标 ID：{{ e.target_id || '无' }} · IP：{{ e.ip || '无' }}</p>
        <p v-for="(v, k) in e.detail" :key="k">{{ k }}：{{ v }}</p>
      </details>
      <NPagination
        v-if="total > 20"
        :page="page"
        :page-size="20"
        :item-count="total"
        :page-slot="5"
        @update:page="load"
    /></template>
    <template v-else-if="storage">
      <p v-if="storage.disk.warning" role="alert">
        磁盘使用率已达 80% 以上，达到 90% 将暂停上传。
      </p>
      <p>
        磁盘 ·
        {{
          storage.disk.free_bytes === null
            ? '未配置容量探测'
            : `剩余 ${size(storage.disk.free_bytes)}，已用 ${storage.disk.used_percent?.toFixed(1)}%`
        }}
      </p>
      <h3>
        存储分布 ·
        {{ size(storage.by_kind.reduce((n, k) => n + k.size_bytes, 0)) }}
      </h3>
      <div v-for="r in storage.by_kind" :key="r.kind" class="admin-row">
        <div>{{ names[r.kind] }} · {{ r.objects }} 份</div>
        {{ size(r.size_bytes) }}
      </div>
      <h3>用户用量前 20 · 每人配额 {{ size(storage.quota_bytes) }}</h3>
      <div v-for="r in storage.top_users" :key="r.username" class="admin-row">
        <div>
          {{ r.username
          }}<small
            >已用 {{ size(r.size_bytes) }} · 预留
            {{ size(r.reserved_bytes) }}</small
          >
        </div>
        <progress
          :aria-label="r.username"
          :value="r.size_bytes + r.reserved_bytes"
          :max="storage.quota_bytes"
        />
      </div>
      <h3>近七天新增且仍在存储的文件 (UTC)</h3>
      <p v-if="!storage.recent_additions.length">暂无新增文件</p>
      <div
        v-for="r in storage.recent_additions"
        :key="r.kind + r.day"
        class="admin-row"
      >
        <div>{{ r.day }} · {{ names[r.kind] }}</div>
        {{ size(r.size_bytes) }}
      </div>
    </template>
  </div>
</template>
