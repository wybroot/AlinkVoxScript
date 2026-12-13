<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  NButton,
  NCard,
  NCheckbox,
  NProgress,
  NTag,
  NInput,
  NModal,
  useMessage,
} from 'naive-ui'
import { Pencil, Trash2 } from '@lucide/vue'
import WorkbenchHeader from '../components/WorkbenchHeader.vue'
import TranscriptEditor from '../components/TranscriptEditor.vue'
import TranscriptSpeakers from '../components/TranscriptSpeakers.vue'
import TranscriptVersions from '../components/TranscriptVersions.vue'
import TranscriptSummary from '../components/TranscriptSummary.vue'
import TranscriptExport from '../components/TranscriptExport.vue'
import TranscriptMembers from '../components/TranscriptMembers.vue'
import TagBrowser from '../components/TagBrowser.vue'
import { useApi } from '../api'
import { errorMessage, jobError } from '../api/errors'
import { useTranscriptsStore } from '../stores/transcripts'
import { activeSegment, formatTime } from '../lib/player'
import { mediaUrl, type Segment } from '../api/transcripts'
const api = useApi(),
  records = useTranscriptsStore(),
  route = useRoute()
const audio = ref<HTMLAudioElement | null>(null),
  audioUrl = ref(''),
  audioError = ref(''),
  error = ref(''),
  currentTime = ref(0),
  follow = ref(true),
  busy = ref(false),
  moreBusy = ref(false)
const editing = ref(false)
const router = useRouter(),
  toast = useMessage()
const action = ref<'rename' | 'delete' | null>(null),
  newTitle = ref(''),
  saving = ref(false)
function rename() {
  if (!records.detail) return
  newTitle.value = records.detail.title
  action.value = 'rename'
}
async function applyAction() {
  const detail = records.detail
  if (!detail || !action.value || saving.value) return
  const path = '/transcripts/' + detail.id
  saving.value = true
  try {
    if (action.value === 'delete') {
      await api.delete(path)
      if (route.params.id === detail.id) await router.replace('/')
    } else {
      const { data } = await api.patch(path, { title: newTitle.value.trim() })
      if (records.detail?.id === detail.id) records.detail.title = data.title
    }
    action.value = null
  } catch (e) {
    toast.error(errorMessage(e))
  } finally {
    saving.value = false
  }
}
watch(
  () => route.params.id,
  () => {
    action.value = null
  },
)
const activeId = computed(() =>
  activeSegment(records.segments, currentTime.value),
)
const pending = computed(() =>
  ['queued', 'processing'].includes(records.detail?.status || ''),
)
let timer: ReturnType<typeof setTimeout> | undefined,
  active = true,
  epoch = 0,
  signedUntil = 0
let loadedId = ''
function updateTime() {
  currentTime.value = audio.value?.currentTime || 0
}
async function loadAudio(id: string) {
  const requestEpoch = epoch
  audioError.value = ''
  try {
    const { data } = await api.get<{ url: string; expires_at: string }>(
      `/transcripts/${id}/audio`,
      { params: { redirect: false } },
    )
    if (!active || epoch !== requestEpoch) return
    audioUrl.value = mediaUrl(data.url)
    signedUntil = Date.parse(data.expires_at)
  } catch (cause) {
    if (active && epoch === requestEpoch) audioError.value = errorMessage(cause)
  }
}
async function refresh() {
  const requestEpoch = epoch,
    id = String(route.params.id)
  error.value = ''
  try {
    const data = await records.loadDetail(api, id)
    if (!active || epoch !== requestEpoch || !data) return
    const interrupted = data.source_type === 'live' && data.status === 'failed'
    if ((data.status === 'done' || interrupted) && loadedId !== id) {
      await records.loadSegments(api, id)
      if (!active || epoch !== requestEpoch) return
      loadedId = id
      if (!interrupted && data.audio_saved) await loadAudio(id)
    }
  } catch (cause) {
    if (active && epoch === requestEpoch) {
      records.clear()
      audioUrl.value = ''
      error.value = errorMessage(cause)
    }
  } finally {
    if (active && epoch === requestEpoch && (pending.value || error.value))
      timer = setTimeout(
        () => {
          void refresh()
        },
        error.value ? 5000 : 2000,
      )
  }
}
async function retry() {
  clearTimeout(timer)
  loadedId = ''
  await refresh()
}
async function cancel() {
  if (!records.detail?.latest_job) return
  busy.value = true
  try {
    await api.post(`/jobs/${records.detail.latest_job.id}/cancel`)
    clearTimeout(timer)
    await refresh()
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = false
  }
}
async function more() {
  moreBusy.value = true
  try {
    await records.loadSegments(api, String(route.params.id), true)
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    moreBusy.value = false
  }
}
async function seek(segment: Segment) {
  if (!audio.value || !audioUrl.value) return
  if (Date.now() > signedUntil - 30000) {
    await loadAudio(String(route.params.id))
    await nextTick()
  }
  audio.value.currentTime = segment.start_ms / 1000
  currentTime.value = segment.start_ms / 1000
  try {
    await audio.value.play()
  } catch {
    /* Native controls remain available. */
  }
}
const speakers = computed(
  () => new Map(records.detail?.speakers.map((s) => [s.id, s])),
)
watch(
  () => route.params.id,
  () => {
    epoch++
    clearTimeout(timer)
    records.clear()
    audioUrl.value = ''
    editing.value = false
    audioError.value = ''
    currentTime.value = 0
    loadedId = ''
    void refresh()
  },
  { immediate: true },
)
watch(activeId, async (id) => {
  if (!id || !follow.value) return
  await nextTick()
  document
    .getElementById(`segment-${id}`)
    ?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
})
onBeforeUnmount(() => {
  active = false
  epoch++
  clearTimeout(timer)
  audio.value?.pause()
  records.clear()
})
</script>
<template>
  <main>
    <WorkbenchHeader /><RouterLink to="/" class="back-link"
      >← 返回工作台</RouterLink
    >
    <p v-if="error" role="alert" class="error">
      {{ error }} <NButton size="small" @click="retry">重试</NButton>
    </p>
    <template v-if="records.detail">
      <section class="page-heading">
        <div>
          <h1>{{ records.detail.title }}</h1>
          <p class="muted">
            {{ new Date(records.detail.created_at).toLocaleString() }} ·
            {{ formatTime(records.detail.duration_ms) }} ·
            {{ records.detail.char_count }} 字
          </p>
        </div>
        <div class="actions">
          <NTag>{{
            records.detail.my_permission === 'owner'
              ? '我的转写'
              : records.detail.my_permission === 'edit'
                ? '协作成员'
                : '只读成员'
          }}</NTag>
          <template
            v-if="
              !pending && !editing && records.detail.my_permission !== 'view'
            "
          >
            <NButton
              circle
              quaternary
              title="修改标题"
              aria-label="修改标题"
              @click="rename"
              ><Pencil :size="17"
            /></NButton>
            <NButton
              v-if="records.detail.my_permission === 'owner'"
              circle
              quaternary
              type="error"
              title="删除转写"
              aria-label="删除转写"
              @click="action = 'delete'"
              ><Trash2 :size="17"
            /></NButton>
          </template>
        </div>
      </section>
      <NModal
        :show="!!action"
        preset="card"
        :title="action === 'delete' ? '删除转写' : '修改标题'"
        style="width: min(440px, 94vw)"
        :closable="!saving"
        :mask-closable="!saving"
        :close-on-esc="!saving"
        @update:show="action = null"
      >
        <p v-if="action === 'delete'" style="overflow-wrap: anywhere">
          确认删除《{{
            records.detail.title
          }}》？所有成员将失去访问权限，关联音频和导出文件将被清理。此操作无法撤销。
        </p>
        <NInput
          v-else
          v-model:value="newTitle"
          :input-props="{ 'aria-label': '新标题' }"
          :maxlength="255"
          :disabled="saving"
          @keyup.enter="newTitle.trim() && applyAction()"
        />
        <template #footer
          ><div class="actions">
            <NButton :disabled="saving" @click="action = null">取消</NButton>
            <NButton
              :loading="saving"
              :disabled="action === 'rename' && !newTitle.trim()"
              :type="action === 'delete' ? 'error' : 'primary'"
              @click="applyAction"
              >{{ action === 'delete' ? '确认删除' : '保存标题' }}</NButton
            >
          </div></template
        >
      </NModal>
      <RouterLink
        v-if="records.detail.active_session_id"
        :to="'/live/' + records.detail.active_session_id"
        >返回主持台</RouterLink
      >
      <NCard v-else-if="pending" title="正在整理你的音频" class="status-card"
        ><p>
          {{
            records.detail.status === 'queued'
              ? '任务已排队，请稍候。'
              : '正在识别音频，完成后会自动显示转写内容。'
          }}
        </p>
        <NProgress
          type="line"
          :percentage="records.detail.latest_job?.progress || 0"
          :processing="true"
        /><NButton
          v-if="
            records.detail.my_permission === 'owner' &&
            records.detail.latest_job
          "
          :loading="busy"
          @click="cancel"
          >取消转写</NButton
        ></NCard
      >
      <NCard
        v-else-if="
          records.detail.status === 'failed' &&
          records.detail.source_type !== 'live'
        "
        title="转写未完成"
        ><p role="status">
          {{
            records.detail.latest_job?.status === 'canceled'
              ? '转写已取消。'
              : jobError(records.detail.latest_job?.error || null)
          }}
        </p>
        <RouterLink to="/">返回工作台重新上传</RouterLink></NCard
      >
      <template v-else>
        <p v-if="records.detail.status === 'failed'" role="status">
          实时会话已中断，仅保留中断前确认的文字。
        </p>
        <NCard
          v-else-if="records.detail.audio_saved"
          class="player-card"
          title="音频回放"
          ><audio
            v-if="audioUrl"
            ref="audio"
            :src="audioUrl"
            controls
            preload="metadata"
            aria-label="音频播放器"
            @timeupdate="updateTime"
            @seeking="updateTime"
            @error="audioError = '音频加载失败，请重新获取播放地址。'"
          />
          <p v-else-if="!audioError" role="status">正在获取播放音频…</p>
          <p v-if="audioError" role="alert" class="error">
            {{ audioError }}
            <NButton size="small" @click="loadAudio(String(route.params.id))"
              >重新获取音频</NButton
            >
          </p></NCard
        >
        <TranscriptEditor
          v-if="editing"
          :key="records.detail.id"
          :detail="records.detail"
          @close="editing = false"
          @saved="
            () => {
              editing = false
              retry()
            }
          "
        />
        <NCard v-else title="转写内容"
          ><template v-if="audioUrl" #header-extra
            ><NCheckbox v-model:checked="follow">跟随播放</NCheckbox></template
          >
          <div v-if="records.detail.status === 'done'" class="edit-tools">
            <TranscriptExport
              :id="records.detail.id"
              :key="`export-${records.detail.id}-${records.detail.current_version}`"
            />
            <TranscriptVersions
              :key="'versions' + records.detail.id"
              :detail="records.detail"
              @refresh="retry"
            />
            <TranscriptSpeakers
              v-if="
                records.detail.speakers.length &&
                records.detail.my_permission !== 'view'
              "
              :key="records.detail.id"
              :detail="records.detail"
              @refresh="retry"
            />
            <TagBrowser
              :key="records.detail.id"
              :detail="records.detail"
              @assigned="
                (tags) => {
                  if (records.detail) records.detail.tags = tags
                }
              "
            />
            <span class="muted"
              >版本 {{ records.detail.current_version }}
              {{ records.detail.locked ? ' · 已锁定' : '' }}</span
            >
            <NButton
              v-if="records.detail.my_permission !== 'view'"
              :disabled="records.detail.locked || !records.segmentTotal"
              size="small"
              @click="editing = true"
              >编辑段落</NButton
            >
            <TranscriptMembers
              v-if="records.detail.my_permission === 'owner'"
              :id="records.detail.id"
              :key="records.detail.id"
            />
          </div>
          <p v-if="!records.segmentTotal" class="muted">
            {{
              records.detail.status === 'failed'
                ? '中断前没有已确认的字幕。'
                : '此音频未识别到语音内容。'
            }}
          </p>
          <ol class="segment-list">
            <li
              v-for="segment in records.segments"
              :id="`segment-${segment.id}`"
              :key="segment.id"
              :class="{ active: !!audioUrl && activeId === segment.id }"
              :data-seq="segment.seq"
            >
              <component
                :is="audioUrl ? 'button' : 'div'"
                :class="{ 'text-segment': !audioUrl }"
                :type="audioUrl ? 'button' : undefined"
                :aria-label="
                  audioUrl
                    ? `跳转到 ${formatTime(segment.start_ms)}`
                    : undefined
                "
                :aria-current="
                  audioUrl && activeId === segment.id ? 'true' : undefined
                "
                @click="seek(segment)"
              >
                <time>{{ formatTime(segment.start_ms) }}</time><span
                  ><strong
                    v-if="segment.speaker_id"
                    class="speaker"
                    :style="{
                      '--marker': speakers.get(segment.speaker_id)?.color,
                    }"
                    >{{
                      speakers.get(segment.speaker_id)?.display_name ||
                      speakers.get(segment.speaker_id)?.label
                    }}</strong
                  >{{ segment.text }}</span
                >
              </component>
            </li>
          </ol>
          <NButton
            v-if="records.segments.length < records.segmentTotal"
            :loading="moreBusy"
            @click="more"
            >加载更多（{{ records.segments.length }} /
            {{ records.segmentTotal }}）</NButton
          >
        </NCard>
        <TranscriptSummary
          v-if="records.detail.status === 'done'"
          :id="records.detail.id"
          :key="'summary-' + records.detail.id"
        />
      </template>
    </template>
    <p v-else-if="!error" role="status">正在加载转写…</p>
  </main>
</template>
<style scoped>
.text-segment {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 16px;
  padding: 12px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}
.page-heading > div:first-child {
  min-width: 0;
  overflow-wrap: anywhere;
}
.page-heading .actions {
  flex-shrink: 0;
}
.summary {
  padding: 18px 0;
}
.summary summary {
  cursor: pointer;
  font-weight: 600;
}
.speaker::before {
  content: '';
  display: inline-block;
  background: var(--marker);
  width: 9px;
  height: 9px;
  margin-right: 6px;
  border-radius: 50%;
  box-shadow: inset 0 0 0 1px #0002;
}
.edit-tools {
  flex-wrap: wrap;
  display: flex;
  align-items: center;
  gap: 14px;
  margin-bottom: 12px;
}
</style>
