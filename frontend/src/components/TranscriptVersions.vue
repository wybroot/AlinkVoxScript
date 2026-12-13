<script setup lang="ts">
import { ref, computed } from 'vue'
import { NButton, NModal, NPopconfirm } from 'naive-ui'
import { History, Lock, LockOpen } from '@lucide/vue'
import type { Detail } from '../api/transcripts'
import { useApi } from '../api'
import { errorMessage, staleTranscript } from '../api/errors'
import { formatTime } from '../lib/player'
interface Version {
  version_no: number
  created_at: string
  locked: boolean
}
interface Snapshot {
  segments: {
    seq: number
    start_ms: number
    text: string
    speaker_label: string | null
  }[]
  speakers: { label: string; display_name: string | null }[]
}
const props = defineProps<{ detail: Detail }>()
const emit = defineEmits<{ refresh: [] }>()
const api = useApi(),
  path = '/transcripts/' + props.detail.id + '/versions'
const editable = computed(() => props.detail.my_permission !== 'view')
const open = ref(false),
  stale = ref(false),
  busy = ref(false),
  error = ref(''),
  versions = ref<Version[]>([]),
  selected = ref(0),
  snapshot = ref<Snapshot>()
async function preview(no: number) {
  selected.value = no
  snapshot.value = undefined
  error.value = ''
  try {
    const { data } = await api.get(path + '/' + no)
    if (selected.value === no) snapshot.value = data.snapshot
  } catch (e) {
    if (selected.value === no) error.value = errorMessage(e)
  }
}
async function show() {
  stale.value = false
  open.value = true
  busy.value = true
  error.value = ''
  snapshot.value = undefined
  selected.value = 0
  versions.value = []
  try {
    versions.value = (await api.get(path)).data
    if (versions.value.length) await preview(versions.value[0].version_no)
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
async function change(action: 'restore' | 'lock' | 'unlock' | 'snapshot') {
  if (busy.value) return
  const no =
    action === 'restore' ? selected.value : props.detail.current_version
  busy.value = true
  error.value = ''
  try {
    await api.post(
      action === 'snapshot' ? path : path + '/' + no + '/' + action,
      undefined,
      {
        params:
          action === 'snapshot' || action === 'restore'
            ? { base_version: props.detail.current_version }
            : undefined,
      },
    )
    refresh()
  } catch (e) {
    stale.value = staleTranscript(e)
    error.value = stale.value
      ? '稿件或权限已变化，本次操作未执行。请加载最新稿后重新核对。'
      : errorMessage(e)
  } finally {
    busy.value = false
  }
}
function refresh() {
  open.value = false
  emit('refresh')
}
</script>
<template>
  <NButton size="small" @click="show"
    ><template #icon><History :size="16" /></template>版本历史</NButton
  >
  <NModal
    v-model:show="open"
    preset="card"
    title="版本历史"
    :style="{ width: 'min(780px,96%)' }"
  >
    <div class="controls">
      <strong
        >当前版本 {{ detail.current_version
        }}{{ detail.locked ? ' · 已锁定' : '' }}</strong
      >
      <NButton v-if="stale" size="small" @click="refresh">加载最新稿</NButton>
      <template v-else-if="editable">
        <NButton
          v-if="!detail.locked"
          size="small"
          :disabled="busy"
          @click="change('snapshot')"
          >保存快照</NButton
        >
        <NButton
          size="small"
          :disabled="busy"
          @click="change(detail.locked ? 'unlock' : 'lock')"
        >
          <template #icon
            ><LockOpen v-if="detail.locked" :size="16" /><Lock
              v-else
              :size="16"
          /></template>
          {{ detail.locked ? '解锁' : '锁定' }}</NButton
        >
      </template>
    </div>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <p v-if="busy" role="status">正在加载…</p>
    <p v-else-if="!versions.length && !error" class="muted">暂无历史版本</p>
    <div v-else-if="versions.length" class="history">
      <nav aria-label="历史版本">
        <button
          v-for="v in versions"
          :key="v.version_no"
          :aria-pressed="v.version_no === selected"
          @click="preview(v.version_no)"
        >
          版本 {{ v.version_no }} {{ v.locked ? ' · 锁定' : ''
          }}<small>{{ new Date(v.created_at).toLocaleString() }}</small>
        </button>
      </nav>
      <section v-if="snapshot" :key="selected" aria-label="版本预览">
        <p v-if="!snapshot.segments.length">没有段落</p>
        <p v-for="s in snapshot.segments" :key="s.seq">
          <time>{{ formatTime(s.start_ms) }}</time>
          <strong v-if="s.speaker_label"
            >{{
              snapshot.speakers.find((x) => x.label === s.speaker_label)
                ?.display_name || s.speaker_label
            }}：</strong
          >{{ s.text }}
        </p>
      </section>
    </div>
    <template #footer>
      <NPopconfirm
        v-if="snapshot && editable && !detail.locked && !stale"
        positive-text="确认恢复"
        negative-text="取消"
        @positive-click="change('restore')"
      >
        <template #trigger
          ><NButton type="primary" :disabled="busy"
            >恢复版本 {{ selected }}</NButton
          ></template
        >
        当前稿件将存入历史，确认恢复版本 {{ selected }}？
      </NPopconfirm>
    </template>
  </NModal>
</template>
<style scoped>
.controls {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  align-items: center;
  margin-bottom: 16px;
}
.controls strong {
  margin-right: auto;
}
.history {
  display: grid;
  grid-template-columns: 195px minmax(0, 1fr);
  gap: 18px;
  border-top: 1px solid #dce6e8;
  padding-top: 12px;
}
nav,
section {
  overflow: auto;
  max-height: 50vh;
}
nav button {
  display: block;
  width: 100%;
  padding: 12px;
  border: none;
  border-radius: 5px;
  text-align: left;
  background: none;
  color: #203946;
  cursor: pointer;
  font: inherit;
}
nav button:hover,
nav button[aria-pressed='true'] {
  background: #e0f3ec;
  color: #066a55;
}
small {
  display: block;
  color: #566d7d;
}
section p {
  margin: 6px 0 18px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
time {
  color: #607788;
  margin-right: 12px;
}
@media (max-width: 600px) {
  .history {
    grid-template-columns: 100%;
  }
  nav {
    display: flex;
  }
  nav button {
    min-width: 160px;
  }
  section {
    max-height: 35vh;
  }
}
</style>
