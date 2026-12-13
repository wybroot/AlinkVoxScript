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
import {
  Pencil,
  Trash2,
  RotateCcw,
  ArrowLeft,
  Headphones,
  Clock3,
  CalendarDays,
  Text,
} from '@lucide/vue'
import axios from 'axios'
import WorkbenchHeader from '../components/WorkbenchHeader.vue'
import TranscriptEditor from '../components/TranscriptEditor.vue'
import TranscriptFind from '../components/TranscriptFind.vue'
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
  audioExpired = ref(false),
  error = ref(''),
  currentTime = ref(0),
  follow = ref(true),
  busy = ref(false),
  moreBusy = ref(false)
const editing = ref(false)
const editor = ref<InstanceType<typeof TranscriptEditor>>()
function leaveEditor() {
  if (editor.value && !editor.value.leave()) return false
  editing.value = false
  return true
}
const targetSeq = computed(() => {
  const seq = Number(route.query.seq)
  return Number.isInteger(seq) && seq > 0 && seq <= 2147483647 ? seq : undefined
})
const initial = ref(
  targetSeq.value && records.library.anchor === route.params.id
    ? records.listQuery
    : '',
)
const finding = ref(false)
const selected = ref<number | undefined>(targetSeq.value)
const occurrence = ref(0)
const keyword = ref('')
const marked = computed(() => {
  const row = records.segments.find((s) => s.seq === selected.value)
  if (!row || !keyword.value) return
  const literal = keyword.value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  return row.text.split(new RegExp('(' + literal + ')', 'iu'))
})
async function selectMatch(
  seq: number | undefined,
  index: number,
  term: string,
) {
  selected.value = seq
  occurrence.value = index
  keyword.value = term
  if (!seq) return
  if (audio.value && !audio.value.paused) follow.value = false
  await nextTick()
  document
    .querySelector('.segment-list mark.current')
    ?.scrollIntoView({ block: 'center' })
}
const loadedThrough = computed(
  () => (records.firstPage - 1) * 100 + records.segments.length,
)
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
  if (audio.value && !audio.value.paused && !audio.value.seeking)
    void followTime()
}
async function followTime() {
  if (
    !follow.value ||
    !audio.value ||
    editing.value ||
    moreBusy.value ||
    finding.value ||
    !loadedId
  )
    return
  const ms = Math.round(audio.value.currentTime * 1000)
  if (records.coversTime(ms)) return
  const requestEpoch = epoch
  moreBusy.value = true
  try {
    await records.loadSegments(api, loadedId, false, undefined, ms)
  } catch (cause) {
    if (active && requestEpoch === epoch) {
      follow.value = false
      toast.error(errorMessage(cause))
    }
  } finally {
    if (active && requestEpoch === epoch) moreBusy.value = false
  }
  // A second seek can finish while the first page is still in flight.
  if (
    active &&
    requestEpoch === epoch &&
    audio.value &&
    ms !== Math.round(audio.value.currentTime * 1000)
  )
    void followTime()
}
watch(follow, (enabled) => {
  if (enabled) void followTime()
})
async function loadAudio(id: string) {
  const requestEpoch = epoch
  audioError.value = ''
  try {
    const { data } = await api.get<{ url: string; expires_at: string }>(
      `/transcripts/${id}/audio`,
      { params: { redirect: false } },
    )
    if (!active || epoch !== requestEpoch || records.detail?.id !== id) return
    audioUrl.value = mediaUrl(data.url)
    signedUntil = Date.parse(data.expires_at)
  } catch (cause) {
    if (!active || epoch !== requestEpoch || records.detail?.id !== id) return
    if (
      axios.isAxiosError(cause) &&
      cause.response?.data?.code === 'FILE_EXPIRED'
    ) {
      audioExpired.value = true
      audioUrl.value = ''
    } else audioError.value = errorMessage(cause)
  }
}
async function refresh(focusSeq = targetSeq.value) {
  const requestEpoch = epoch,
    id = String(route.params.id)
  error.value = ''
  try {
    const data = await records.loadDetail(api, id)
    if (!active || epoch !== requestEpoch || !data) return
    const interrupted = data.source_type === 'live' && data.status === 'failed'
    if ((data.status === 'done' || interrupted) && loadedId !== id) {
      if (
        !interrupted &&
        data.audio_saved &&
        !audioUrl.value &&
        !audioExpired.value
      )
        void loadAudio(id)
      await records.loadSegments(api, id, false, focusSeq)
      if (!active || epoch !== requestEpoch) return
      loadedId = id
      if (focusSeq && active && epoch === requestEpoch) {
        await nextTick()
        const hit = records.segments.find((row) => row.seq === focusSeq)
        if (hit)
          document
            .getElementById('segment-' + hit.id)
            ?.scrollIntoView({ block: 'center' })
      }
    }
  } catch (cause) {
    if (active && epoch === requestEpoch) {
      records.clearContent()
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
async function afterSave(seq?: number) {
  editing.value = false
  initial.value = ''
  keyword.value = ''
  selected.value = seq
  loadedId = ''
  await refresh(seq)
}
async function requeue() {
  const job = records.detail?.latest_job
  if (!job || !records.detail?.can_retry || busy.value) return
  const requestEpoch = epoch
  busy.value = true
  try {
    await api.post('/jobs/' + job.id + '/retry')
  } catch (cause) {
    if (epoch !== requestEpoch) return
    if (axios.isAxiosError(cause) && cause.response?.status === 409)
      toast.info('任务状态已变化，已刷新进度。')
    else toast.error(errorMessage(cause))
  } finally {
    if (epoch === requestEpoch) {
      busy.value = false
      await retry()
    }
  }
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
async function more(previous = false) {
  if (moreBusy.value) return
  moreBusy.value = true
  try {
    const first = records.segments[0]
    await records.loadSegments(
      api,
      String(route.params.id),
      previous ? 'previous' : true,
    )
    if (previous && first) {
      await nextTick()
      document
        .getElementById('segment-' + first.id)
        ?.scrollIntoView({ block: 'end' })
    }
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    moreBusy.value = false
  }
}
type Clip = Pick<Segment, 'seq' | 'start_ms' | 'end_ms'>
const preview = ref<Clip>()
let clipTimer = 0
function stopPreview() {
  clearTimeout(clipTimer)
  if (!preview.value) return
  preview.value = undefined
  audio.value?.pause()
}
function checkPreview() {
  clearTimeout(clipTimer)
  const player = audio.value
  if (!preview.value || !player || player.paused || player.seeking) return
  // Schedule against media time, not wall time: playback may stall or change speed.
  const remaining = preview.value.end_ms - player.currentTime * 1000
  if (remaining <= 0) stopPreview()
  else if (player.playbackRate > 0)
    clipTimer = window.setTimeout(
      checkPreview,
      Math.min(1000, Math.max(10, remaining / player.playbackRate)),
    )
}
watch(editing, () => stopPreview())
async function seek(segment: Clip, single = false) {
  if (!audio.value || !audioUrl.value) return
  stopPreview()
  if (single) preview.value = segment
  if (Date.now() > signedUntil - 30000) {
    const player = audio.value
    await loadAudio(String(route.params.id))
    await nextTick()
    if (single && preview.value?.seq !== segment.seq) return
    if (audio.value !== player || !audioUrl.value || audioError.value) {
      stopPreview()
      return
    }
  }
  audio.value.currentTime = segment.start_ms / 1000
  currentTime.value = segment.start_ms / 1000
  try {
    await audio.value.play()
  } catch {
    if (single && preview.value?.seq === segment.seq) {
      stopPreview()
      toast.error('本段回听失败，请检查播放音频。')
    }
  }
}
const speakers = computed(
  () => new Map(records.detail?.speakers.map((s) => [s.id, s])),
)
watch(
  () => [route.params.id, targetSeq.value],
  () => {
    epoch++
    if (loadedId && loadedId !== route.params.id) initial.value = ''
    selected.value = targetSeq.value
    keyword.value = ''
    clearTimeout(timer)
    records.clearContent()
    audioUrl.value = ''
    editing.value = false
    audioError.value = ''
    currentTime.value = 0
    audioExpired.value = false
    moreBusy.value = false
    follow.value = true
    loadedId = ''
    void refresh()
  },
  { immediate: true },
)
watch(activeId, async (id) => {
  if (!id || !follow.value || editing.value || finding.value || !audio.value)
    return
  await nextTick()
  document
    .getElementById(`segment-${id}`)
    ?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
})
onBeforeUnmount(() => {
  stopPreview()
  active = false
  epoch++
  clearTimeout(timer)
  audio.value?.pause()
  records.clearContent()
})
</script>
<template>
  <main class="transcript">
    <WorkbenchHeader :before-logout="leaveEditor" /><RouterLink
      to="/"
      class="back-link"
      ><ArrowLeft :size="16" />返回工作台</RouterLink
    >
    <p v-if="error" role="alert" class="error">
      {{ error }} <NButton size="small" @click="retry">重试</NButton>
    </p>
    <template v-if="records.detail">
      <section class="page-heading">
        <div>
          <h1>{{ records.detail.title }}</h1>
          <p class="muted record-meta">
            <span
              ><CalendarDays :size="14" />{{
                new Date(records.detail.created_at).toLocaleString()
              }}</span
            >
            <span
              ><Clock3 :size="14" />{{
                formatTime(records.detail.duration_ms)
              }}</span
            >
            <span><Text :size="14" />{{ records.detail.char_count }} 字</span>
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
        <template v-if="records.detail.my_permission === 'owner'">
          <NButton
            v-if="records.detail.can_retry"
            type="primary"
            :loading="busy"
            @click="requeue"
          >
            <template #icon><RotateCcw /></template>重新转写
          </NButton>
          <template v-else>
            <p>原件已不可用，请重新上传。</p>
            <RouterLink to="/">返回工作台重新上传</RouterLink>
          </template>
        </template></NCard
      >
      <template v-else>
        <p v-if="records.detail.status === 'failed'" role="status">
          实时会话已中断，仅保留中断前确认的文字。
        </p>
        <p v-else-if="audioExpired" role="status" class="muted">
          播放音频已过期或不可用，文字稿仍可查看。
        </p>
        <NCard
          v-else-if="records.detail.audio_saved"
          class="player-card"
          :class="{ editing }"
          ><template #header
            ><span class="playback-title"
              ><Headphones :size="18" />音频回放</span
            ></template
          ><audio
            v-if="audioUrl"
            ref="audio"
            :src="audioUrl"
            controls
            preload="metadata"
            aria-label="音频播放器"
            @timeupdate="updateTime"
            @seeking="updateTime"
            @seeked="followTime"
            @play="followTime"
            @playing="checkPreview"
            @ratechange="checkPreview"
            @pause="audio?.paused && stopPreview()"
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
          ref="editor"
          :key="records.detail.id"
          :detail="records.detail"
          :focus-seq="selected"
          :playable="!!audioUrl && !audioExpired && !audioError"
          :playing="preview?.seq"
          @preview="seek($event, true)"
          @stop="stopPreview"
          @close="editing = false"
          @saved="afterSave"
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
              :disabled="
                records.detail.locked ||
                !records.segmentTotal ||
                finding ||
                moreBusy
              "
              size="small"
              type="primary"
              @click="editing = true"
              ><template #icon><Pencil :size="15" /></template>编辑段落</NButton
            >
            <TranscriptMembers
              v-if="records.detail.my_permission === 'owner'"
              :id="records.detail.id"
              :key="records.detail.id"
            />
          </div>
          <TranscriptFind
            v-if="records.segmentTotal"
            :id="records.detail.id"
            :initial="initial"
            :disabled="moreBusy"
            @select="selectMatch"
            @loading="finding = $event"
          />
          <p v-if="!records.segmentTotal" class="muted">
            {{
              records.detail.status === 'failed'
                ? '中断前没有已确认的字幕。'
                : '此音频未识别到语音内容。'
            }}
          </p>
          <NButton
            v-if="records.firstPage > 1"
            :disabled="finding"
            :loading="moreBusy"
            @click="more(true)"
            >加载更早段落</NButton
          >
          <ol class="segment-list">
            <li
              v-for="segment in records.segments"
              :id="`segment-${segment.id}`"
              :key="segment.id"
              :class="{
                active: !!audioUrl && activeId === segment.id,
                matched: selected === segment.seq,
              }"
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
                  ><template v-if="segment.seq === selected && marked"
                    ><template v-for="(part, i) in marked" :key="i"
                      ><mark
                        v-if="i % 2"
                        :class="{ current: i === occurrence * 2 + 1 }"
                        >{{ part }}</mark
                      ><template v-else>{{ part }}</template></template
                    ></template
                  ><template v-else>{{ segment.text }}</template></span
                >
              </component>
            </li>
          </ol>
          <NButton
            v-if="loadedThrough < records.segmentTotal"
            :disabled="finding"
            :loading="moreBusy"
            @click="more()"
            >加载更多（{{ loadedThrough }} /
            {{ records.segmentTotal }}）</NButton
          >
        </NCard>
        <TranscriptSummary
          v-if="records.detail.status === 'done'"
          :id="records.detail.id"
          :key="'summary-' + records.detail.id"
          :version="records.detail.current_version"
        />
      </template>
    </template>
    <p v-else-if="!error" role="status">正在加载转写…</p>
  </main>
</template>
<style scoped>
.transcript {
  max-width: 1100px;
}
.back-link,
.record-meta,
.record-meta span,
.playback-title {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}
.back-link {
  width: fit-content;
  font-size: 14px;
}
.record-meta {
  margin: 10px 0 0;
  gap: 8px 18px;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}
.player-card {
  background: #e9f4f5;
  border-color: #d4e7ea;
}
.player-card :deep(.n-card-header) {
  padding: 14px 20px 6px;
}
.player-card :deep(.n-card__content) {
  padding: 4px 16px 12px;
}
.playback-title {
  font-size: 15px;
  color: #116371;
}
.segment-list li.active {
  border-color: #087886;
  background: #e7f5f4;
}
.segment-list time {
  font-variant-numeric: tabular-nums;
  color: #096672;
}
.player-card.editing {
  position: static;
}
.segment-list mark {
  background: #ffe3a1;
  color: #463215;
}
.segment-list mark.current {
  background: #116953;
  color: white;
  scroll-margin: 80px;
}
.segment-list .matched {
  background: #fff3c7;
  border-left: 3px solid #b66a0a;
}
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
  gap: 9px;
  border-bottom: 1px solid #e4eaf0;
  padding-bottom: 16px;
  margin-bottom: 12px;
}
</style>
