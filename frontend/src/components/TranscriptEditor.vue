<script setup lang="ts">
import { computed, ref, onBeforeUnmount } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { NButton, NCard } from 'naive-ui'
import { Save } from '@lucide/vue'
import axios from 'axios'
import { useTranscriptsStore } from '../stores/transcripts'
import type { Detail, Page, Segment } from '../api/transcripts'
import { useApi } from '../api'
import { errorMessage } from '../api/errors'
import { changed, draft, reconcile } from '../lib/edit'

const props = defineProps<{ detail: Detail }>()
const emit = defineEmits<{ close: []; saved: [] }>()
const api = useApi()
const path = '/transcripts/' + props.detail.id
const records = useTranscriptsStore()
const base = ref(props.detail.current_version)
const lines = ref(
  records.segments.map((row) => {
    const original = draft(row, props.detail)
    return { seq: row.seq, original, local: { ...original }, conflict: false }
  }),
)
const dirty = computed(() =>
  lines.value.filter((l) => changed(l.original, l.local)),
)
const conflicts = computed(() => lines.value.some((l) => l.conflict))
const error = ref(''),
  busy = ref(false),
  notice = ref('')
function leave() {
  return (
    !busy.value &&
    (!dirty.value.length || window.confirm('放弃尚未保存的修改？'))
  )
}
function warn(event: BeforeUnloadEvent) {
  if (dirty.value.length) {
    event.preventDefault()
    event.returnValue = true
  }
}
window.addEventListener('beforeunload', warn)
onBeforeUnmount(() => window.removeEventListener('beforeunload', warn))
onBeforeRouteLeave(leave)
onBeforeRouteUpdate(leave)

async function mergeLatest() {
  const { data: detail } = await api.get<Detail>(path)
  const next: Segment[] = []
  for (let page = 1; next.length < lines.value.length; page++) {
    const { data } = await api.get<Page<Segment>>(path + '/segments', {
      params: { page, page_size: 100 },
    })
    if (!data.items.length) break
    next.push(...data.items)
  }
  if (lines.value.some((l, i) => next[i]?.seq !== l.seq)) {
    error.value = '段落结构已改变，本地内容已保留。请核对后重新打开。'
    return
  }
  lines.value = lines.value.map((line, i) => {
    const original = draft(next[i], detail)
    const { merged, conflict } = reconcile(line.original, line.local, original)
    return { seq: line.seq, original, local: merged, conflict }
  })
  base.value = detail.current_version
  notice.value =
    '其他人已保存了新版本。' +
    (conflicts.value ? '请核对下方冲突。' : '已合并不同字段，请核对后保存。')
}
async function save() {
  busy.value = true
  notice.value = error.value = ''
  try {
    const changes = dirty.value.map(({ local }) => ({
      ...local,
      speaker_label: local.speaker_label.trim() || null,
    }))
    if (
      changes.some(
        (c) =>
          !c.text.trim() ||
          !Number.isInteger(c.start_ms) ||
          !Number.isInteger(c.end_ms) ||
          c.start_ms < 0 ||
          c.end_ms <= c.start_ms ||
          c.end_ms > props.detail.duration_ms,
      )
    ) {
      error.value = '请检查段落内容与起止时间。'
      return
    }
    await api.put(path + '/segments', { base_version: base.value, changes })
    emit('saved')
  } catch (e) {
    if (
      axios.isAxiosError(e) &&
      e.response?.data?.code === 'VERSION_CONFLICT'
    ) {
      try {
        await mergeLatest()
      } catch (cause) {
        error.value = errorMessage(cause)
      }
    } else error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <NCard title="编辑段落">
    <div class="actions">
      <span>版本 {{ base }} · 已修改 {{ dirty.length }} 段</span>
      <NButton
        size="small"
        :disabled="busy"
        @click="leave() && (notice ? emit('saved') : emit('close'))"
        >取消</NButton
      >
      <NButton
        size="small"
        type="primary"
        :loading="busy"
        :disabled="!dirty.length || conflicts"
        @click="save"
        ><template #icon><Save :size="16" /></template>保存修改</NButton
      >
    </div>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <p v-if="notice" role="alert">{{ notice }}</p>
    <datalist id="speakers">
      <option v-for="s in detail.speakers" :key="s.id" :value="s.label">
        {{ s.display_name }}
      </option>
    </datalist>
    <fieldset
      v-for="line in lines"
      :key="line.seq"
      :disabled="busy"
      :class="{ conflict: line.conflict }"
    >
      <div class="times">
        <strong>#{{ line.seq }}</strong>
        <label
          >开始 (ms)<input
            v-model.number="line.local.start_ms"
            min="0"
            type="number"
        /></label>
        <label
          >结束 (ms)<input
            v-model.number="line.local.end_ms"
            min="1"
            type="number"
        /></label>
        <label
          >说话人<input
            v-model="line.local.speaker_label"
            list="speakers"
            maxlength="32"
            placeholder="未指定"
        /></label>
      </div>
      <textarea
        v-model="line.local.text"
        :aria-label="'段落 ' + line.seq"
        rows="2"
      />
      <template v-if="line.conflict">
        <p>
          最新稿 · {{ line.original.start_ms }} 至 {{ line.original.end_ms }} ms
          · {{ line.original.speaker_label || '未指定' }}<br />{{
            line.original.text
          }}
        </p>
        <NButton size="small" @click="line.conflict = false"
          >保留我的修改</NButton
        >
        <NButton
          size="small"
          @click="
            () => {
              line.local = { ...line.original }
              line.conflict = false
            }
          "
          >采用最新稿</NButton
        >
      </template>
    </fieldset>
  </NCard>
</template>
<style scoped>
.actions,
.times {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.actions {
  position: sticky;
  top: 0;
  background: white;
  padding: 10px 0;
  z-index: 1;
}
.actions span {
  margin-right: auto;
}
fieldset {
  min-width: 0;
  border: 0;
  border-top: 1px solid #dce6e7;
  padding: 16px 0;
}
.times {
  align-items: end;
  margin-bottom: 8px;
}
label {
  flex: 1 1 102px;
  color: #526773;
  font-size: 13px;
}
input,
textarea {
  display: block;
  width: 100%;
  box-sizing: border-box;
  border: 1px solid #c6d5d8;
  border-radius: 5px;
  padding: 8px;
  font: inherit;
  background: white;
  color: #203946;
}
textarea {
  font-size: 16px;
  resize: vertical;
  line-height: 1.6;
}
input:focus,
textarea:focus {
  outline: 2px solid #168575;
}
.conflict {
  background: #fff6df;
  padding: 12px;
  overflow-wrap: anywhere;
}
</style>
