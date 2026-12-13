<script setup lang="ts">
import { computed, ref, onBeforeUnmount, nextTick, onMounted } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { NButton, NCard } from 'naive-ui'
import { Play, RotateCcw, Save, Square } from '@lucide/vue'
import axios from 'axios'
import { useTranscriptsStore } from '../stores/transcripts'
import type { Detail, Page, Segment } from '../api/transcripts'
import { useApi } from '../api'
import { errorMessage, staleTranscript } from '../api/errors'
import { changed, draft, draftError, reconcile, timeError } from '../lib/edit'

const props = defineProps<{
  detail: Detail
  focusSeq?: number
  playable: boolean
  playing?: number
}>()
const emit = defineEmits<{
  close: []
  saved: [seq?: number]
  preview: [row: Pick<Segment, 'seq' | 'start_ms' | 'end_ms'>]
  stop: []
}>()
const api = useApi()
const path = '/transcripts/' + props.detail.id
const records = useTranscriptsStore()
const base = ref(props.detail.current_version)
const latest = ref(props.detail)
const blocked = ref(false)
const refreshOnClose = ref(false)
const fieldNames = {
  text: '正文',
  start_ms: '开始时间',
  end_ms: '结束时间',
  speaker_label: '说话人',
}
const lastEdited = ref(props.focusSeq)
function makeLine(row: Segment) {
  const original = draft(row, latest.value)
  return {
    seq: row.seq,
    original,
    local: { ...original },
    conflicting: [] as (keyof typeof fieldNames)[],
  }
}
function adopt(line: ReturnType<typeof makeLine>) {
  for (const field of line.conflicting)
    Object.assign(line.local, { [field]: line.original[field] })
  line.conflicting = []
}
const lines = ref(records.segments.map(makeLine))
function restore(line: ReturnType<typeof makeLine>) {
  if (props.playing === line.seq) emit('stop')
  line.local = { ...line.original }
  lastEdited.value = dirty.value.at(-1)?.seq ?? props.focusSeq
}
const loading = ref(false)
const hasNext = computed(
  () =>
    (records.firstPage - 1) * 100 + records.segments.length <
    records.segmentTotal,
)
function scrollToLine(seq: number) {
  document
    .getElementById('edit-line-' + seq)
    ?.scrollIntoView({ block: 'center' })
}
onMounted(() => {
  if (props.focusSeq) scrollToLine(props.focusSeq)
})
async function extend(previous: boolean) {
  if (busy.value || loading.value) return
  loading.value = true
  error.value = ''
  const length = lines.value.length
  try {
    await records.loadSegments(
      api,
      props.detail.id,
      previous ? 'previous' : true,
    )
    const count = records.segments.length - length
    if (count <= 0) return
    const added = (
      previous
        ? records.segments.slice(0, count)
        : records.segments.slice(length)
    ).map(makeLine)
    if (previous) lines.value.unshift(...added)
    else lines.value.push(...added)
    await nextTick()
    scrollToLine(added[previous ? count - 1 : 0].seq)
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    loading.value = false
  }
}
const dirty = computed(() =>
  lines.value.filter((l) => changed(l.original, l.local)),
)
const conflict = computed(() => lines.value.find((l) => l.conflicting.length))
const invalid = computed(() =>
  draftError(lines.value, latest.value.duration_ms),
)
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
defineExpose({ leave })
window.addEventListener('beforeunload', warn)
onBeforeUnmount(() => window.removeEventListener('beforeunload', warn))
onBeforeRouteLeave(leave)
onBeforeRouteUpdate(leave)

async function mergeLatest() {
  const { data: detail } = await api.get<Detail>(path)
  if (detail.my_permission === 'view' || detail.locked) {
    error.value = detail.locked
      ? '当前版本已锁定，草稿已保留。'
      : '当前为只读权限，草稿已保留。'
    return
  }
  const next: Segment[] = []
  for (let page = records.firstPage; next.length < lines.value.length; page++) {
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
    const { merged, conflicting } = reconcile(
      line.original,
      line.local,
      original,
    )
    return { seq: line.seq, original, local: merged, conflicting }
  })
  latest.value = detail
  blocked.value = false
  base.value = detail.current_version
  notice.value = conflict.value ? '' : '已加载最新稿，请核对后保存。'
}
async function reload() {
  busy.value = true
  refreshOnClose.value = blocked.value = true
  notice.value = error.value = ''
  try {
    await mergeLatest()
  } catch (cause) {
    error.value = errorMessage(cause) + ' 草稿已保留。'
  } finally {
    busy.value = false
  }
}
async function save() {
  if (invalid.value) {
    scrollToLine(invalid.value.seq)
    return
  }
  busy.value = true
  notice.value = error.value = ''
  try {
    const changes = dirty.value.map(({ local }) => ({
      ...local,
      speaker_label: local.speaker_label.trim() || null,
    }))
    await api.put(path + '/segments', { base_version: base.value, changes })
    emit('saved', lastEdited.value)
  } catch (e) {
    if (
      axios.isAxiosError(e) &&
      e.response?.data?.code === 'VERSION_CONFLICT'
    ) {
      await reload()
    } else if (staleTranscript(e)) {
      refreshOnClose.value = blocked.value = true
      error.value = errorMessage(e) + ' 草稿已保留。'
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
        v-if="conflict"
        size="small"
        type="warning"
        @click="scrollToLine(conflict.seq)"
        >定位冲突 #{{ conflict.seq }}</NButton
      >
      <NButton v-if="blocked" size="small" :loading="busy" @click="reload"
        >加载最新稿</NButton
      >
      <div class="save-actions">
        <NButton
          size="small"
          :disabled="busy"
          @click="leave() && (refreshOnClose ? emit('saved') : emit('close'))"
          >取消</NButton
        >
        <NButton
          size="small"
          type="primary"
          :loading="busy"
          :disabled="blocked || !dirty.length || !!conflict || loading"
          @click="save"
          ><template #icon><Save :size="16" /></template>保存修改</NButton
        >
      </div>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <p v-if="notice" role="alert">{{ notice }}</p>
    </div>
    <datalist id="speakers">
      <option v-for="s in latest.speakers" :key="s.id" :value="s.label">
        {{ s.display_name }}
      </option>
    </datalist>
    <NButton
      v-if="!blocked && records.firstPage > 1"
      :disabled="busy"
      :loading="loading"
      @click="extend(true)"
      >加载更早段落</NButton
    >
    <fieldset
      v-for="line in lines"
      :id="'edit-line-' + line.seq"
      :key="line.seq"
      :disabled="busy || blocked"
      :class="{
        conflict: line.conflicting.length,
        listening: playing === line.seq,
      }"
      @input="lastEdited = line.seq"
    >
      <div class="times">
        <div class="line-tools">
          <strong>#{{ line.seq }}</strong>
          <NButton
            v-if="playable"
            size="small"
            circle
            :type="playing === line.seq ? 'primary' : 'default'"
            :disabled="
              playing !== line.seq &&
              !!timeError(line.local, latest.duration_ms)
            "
            :title="playing === line.seq ? '停止回听' : '回听本段'"
            :aria-label="
              (playing === line.seq ? '停止回听第 ' : '回听第 ') +
              line.seq +
              ' 段'
            "
            @click="
              playing === line.seq
                ? emit('stop')
                : emit('preview', {
                    seq: line.seq,
                    start_ms: line.local.start_ms,
                    end_ms: line.local.end_ms,
                  })
            "
          >
            <template #icon
              ><Square v-if="playing === line.seq" /><Play v-else
            /></template>
          </NButton>
          <NButton
            size="small"
            circle
            :disabled="
              !!line.conflicting.length || !changed(line.original, line.local)
            "
            title="还原本段"
            :aria-label="'还原第 ' + line.seq + ' 段'"
            @click="restore(line)"
          >
            <template #icon><RotateCcw /></template>
          </NButton>
        </div>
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
      <p v-if="invalid?.seq === line.seq" role="alert" class="error">
        第 {{ line.seq }} 段：{{ invalid.message }}
      </p>
      <template v-if="line.conflicting.length">
        <strong
          >冲突字段：{{
            line.conflicting.map((k) => fieldNames[k]).join('、')
          }}</strong
        >
        <p>
          最新稿 · {{ line.original.start_ms }} 至 {{ line.original.end_ms }} ms
          · {{ line.original.speaker_label || '未指定' }}<br />{{
            line.original.text
          }}
        </p>
        <NButton size="small" @click="line.conflicting = []"
          >保留我的修改</NButton
        >
        <NButton size="small" @click="adopt(line)">采用最新稿</NButton>
      </template>
    </fieldset>
    <NButton
      v-if="hasNext && !blocked"
      :disabled="busy"
      :loading="loading"
      @click="extend(false)"
      >加载后续段落</NButton
    >
  </NCard>
</template>
<style scoped>
.actions,
.times,
.line-tools {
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
.save-actions {
  display: flex;
  gap: 10px;
}
.actions p {
  flex-basis: 100%;
  margin: 0;
  overflow-wrap: anywhere;
}
.line-tools {
  min-height: 36px;
  gap: 6px;
}
.listening {
  background: #effaf5;
}
@media (max-width: 600px) {
  .line-tools,
  .times label:last-child {
    flex-basis: 100%;
  }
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
