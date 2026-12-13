<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  ArrowDown,
  Pause,
  ArrowLeft,
  Minus,
  Plus,
  Radio,
  Sun,
  History,
  LoaderCircle,
  Maximize,
  Minimize,
} from '@lucide/vue'
import { useRoute } from 'vue-router'
import { useApi } from '../api'
import { errorMessage } from '../api/errors'
import { useLiveStore, type LiveInfo, type Caption } from '../stores/live'
import { useAuthStore } from '../stores/auth'
import { useLiveSocket } from '../lib/useLiveSocket'
import { formatTime } from '../lib/player'
import './live.css'
const live = useLiveStore(),
  auth = useAuthStore(),
  api = useApi(),
  sid = String(useRoute().params.id)
const error = ref(''),
  title = ref('实时字幕'),
  follow = ref(true),
  normalSize = ref(26),
  screenSize = ref(window.matchMedia('(max-width: 700px)').matches ? 32 : 56),
  screen = ref(false),
  viewer = ref<HTMLElement>(),
  reader = ref<HTMLElement>(),
  polling = ref(false),
  history = ref<Caption[]>([]),
  seen = ref(0)
const highlight = ref(0),
  awake = ref(false),
  wakeHint = ref(false),
  video = ref<HTMLVideoElement>()
const terminal = computed(() => ['failed', 'ended'].includes(live.status))
const size = computed({
  get: () => (screen.value ? screenSize.value : normalSize.value),
  set: (value: number) => {
    if (screen.value) screenSize.value = value
    else normalSize.value = value
  },
})
function fullscreenChanged() {
  screen.value = document.fullscreenElement === viewer.value
  void bottom()
}
async function toggleScreen() {
  if (screen.value) {
    screen.value = false
    if (document.fullscreenElement === viewer.value)
      await document.exitFullscreen().catch(() => {})
  } else {
    screen.value = true
    resume()
    // Keep the high-contrast layout on browsers without native fullscreen.
    if (document.fullscreenEnabled)
      await viewer.value?.requestFullscreen().catch(() => {})
  }
  void bottom()
}
const shown = computed(() => (history.value.length ? history.value : live.rows))
const mode = computed(() =>
  live.status === 'failed'
    ? '会话中断'
    : terminal.value
      ? '已结束'
      : polling.value
        ? '定时刷新'
        : socket.connected.value
          ? '直播中'
          : '连接中',
)
let timer = 0,
  refreshId = 0,
  revisionTimer = 0,
  closed = false,
  pollBusy = false,
  lock: WakeLockSentinel | undefined
const socket = useLiveSocket({
  // Re-read the mutable last sentence across the HTTP -> WS handoff.
  url: () => '/ws/live/' + sid + '?since_seq=' + Math.max(0, live.last - 1),
  protocols: () => [
    'bearer.' +
      btoa(auth.session!.access_token)
        .replaceAll('+', '-')
        .replaceAll('/', '_')
        .replace(/=+$/, ''),
  ],
  receive(event) {
    if (event.type === 'session_state') {
      polling.value = false
      error.value = ''
      clearTimeout(timer)
    }
    const previous = live.last
    live.receive(event)
    if (event.type === 'seg_final' && event.seq > previous + 1)
      void live.sync(api, previous).catch(() => recover(previous))
    if (event.type === 'seg_revise') {
      highlight.value = event.seq
      clearTimeout(revisionTimer)
      revisionTimer = window.setTimeout(() => (highlight.value = 0), 1500)
    }
    if (event.type === 'session_ended') {
      socket.stop()
      releaseWake()
      void recover()
    }
  },
  disconnected(code) {
    if (closed || terminal.value || code === 4403 || code === 4010) {
      if (!closed) void recover(undefined, false)
      return false
    }
    live.partial = ''
    polling.value = true
    void poll()
    return true
  },
  reconnect: async () => {
    await refresh()
  },
})
async function refresh(since?: number) {
  const request = ++refreshId
  const { data } = await api.get<LiveInfo>('/live-sessions/' + sid)
  if (closed || request !== refreshId) return
  if (!terminal.value) live.status = data.status
  title.value = data.title
  await live.sync(api, since)
  if (closed || request !== refreshId) return
  if (terminal.value) {
    live.partial = ''
    polling.value = false
    socket.stop()
    releaseWake()
  }
  error.value = ''
}
async function recover(since?: number, reconnect = true) {
  if (closed) return
  polling.value = true
  clearTimeout(timer)
  try {
    await refresh(since)
    if (reconnect && !closed && !terminal.value && !socket.connected.value) {
      socket.connect()
      void wake()
    }
    polling.value = false
  } catch (e) {
    if (closed) return
    error.value = errorMessage(e)
    timer = window.setTimeout(() => recover(since, reconnect), 3000)
  }
}
async function poll() {
  if (pollBusy || closed || terminal.value || !polling.value) return
  pollBusy = true
  try {
    await refresh()
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    pollBusy = false
    if (!closed && polling.value && terminal.value) {
      void recover()
    } else if (!closed && polling.value) {
      clearTimeout(timer)
      timer = window.setTimeout(poll, 3000)
    }
  }
}
function pause() {
  if (!follow.value) return
  seen.value = live.last
  // Keep the reader's window stable when the live buffer evicts old captions.
  history.value = live.rows.slice()
  follow.value = false
}
function resume() {
  historyRequest++
  loadingHistory.value = false
  history.value = []
  follow.value = true
  void bottom()
}
async function bottom() {
  await nextTick()
  if (reader.value && follow.value)
    reader.value.scrollTop = reader.value.scrollHeight
}
const touching = ref(false)
function scroll() {
  if (!touching.value) return
  const el = reader.value
  if (el && el.scrollHeight - el.clientHeight - el.scrollTop > 50) pause()
}
let historyRequest = 0
const loadingHistory = ref(false)
async function browse(newer = false) {
  if (loadingHistory.value) return
  const first = shown.value[0]?.seq || 1
  if (!newer && first < 2) return
  const last = shown.value.at(-1)?.seq || 0
  const request = ++historyRequest
  loadingHistory.value = true
  pause()
  try {
    const { data } = await api.get('/live-sessions/' + sid + '/segments', {
      params: {
        since_seq: newer ? last : Math.max(0, first - 201),
        limit: newer ? 200 : Math.min(first - 1, 200),
      },
    })
    if (closed || request !== historyRequest || !data.segments.length) return
    history.value = data.segments
    await nextTick()
    if (reader.value)
      reader.value.scrollTop = newer ? 0 : reader.value.scrollHeight
  } catch (e) {
    if (request === historyRequest) error.value = errorMessage(e)
  } finally {
    if (request === historyRequest) loadingHistory.value = false
  }
}
function releaseWake() {
  awake.value = false
  void lock?.release()
  lock = undefined
  const v = video.value
  if (v) {
    v.pause()
    ;(v.srcObject as MediaStream | null)?.getTracks().forEach((t) => t.stop())
    v.srcObject = null
  }
}
async function wake() {
  if (awake.value || document.hidden || closed || terminal.value) return
  try {
    const next = await navigator.wakeLock.request('screen')
    if (closed || document.hidden || terminal.value) {
      void next.release()
      return
    }
    lock = next
    awake.value = true
    next.addEventListener('release', () => {
      if (lock === next) awake.value = false
    })
  } catch {
    try {
      const v = video.value!
      const canvas = document.createElement('canvas')
      canvas.width = canvas.height = 2
      v.srcObject = canvas.captureStream(1)
      canvas.getContext('2d')?.fillRect(0, 0, 2, 2)
      await v.play()
      awake.value = true
    } catch {
      wakeHint.value = true
    }
  }
}
async function visible() {
  if (document.hidden) {
    releaseWake()
    return
  }
  socket.stop()
  await recover()
}
watch(
  () => [
    live.last,
    live.rows.at(-1)?.end_ms,
    live.partial,
    size.value,
    live.revision,
  ],
  () => {
    if (follow.value) void bottom()
  },
)
onMounted(async () => {
  live.open(sid)
  document.addEventListener('visibilitychange', visible)
  document.addEventListener('fullscreenchange', fullscreenChanged)
  window.addEventListener('online', visible)
  window.addEventListener('resize', bottom)
  await visible()
})
onBeforeUnmount(() => {
  closed = true
  live.open('')
  clearTimeout(timer)
  clearTimeout(revisionTimer)
  releaseWake()
  document.removeEventListener('visibilitychange', visible)
  document.removeEventListener('fullscreenchange', fullscreenChanged)
  window.removeEventListener('online', visible)
  window.removeEventListener('resize', bottom)
})
</script>
<template>
  <main ref="viewer" class="viewer" :class="{ projection: screen }">
    <header class="viewer-bar">
      <RouterLink aria-label="返回工作台" title="返回工作台" to="/"
        ><ArrowLeft :size="21"
      /></RouterLink>
      <h1>{{ title }}</h1>
      <span class="mode" :class="{ inactive: terminal }"
        ><Radio :size="16" />{{ mode }}</span
      >
      <button
        :aria-label="screen ? '退出大屏' : '大屏模式'"
        :title="screen ? '退出大屏' : '大屏模式'"
        @click="toggleScreen"
      >
        <Minimize v-if="screen" :size="21" /><Maximize v-else :size="21" />
      </button>
    </header>
    <p v-if="error" class="error">{{ error }}</p>
    <div
      ref="reader"
      class="reader"
      :style="{ fontSize: size + 'px' }"
      tabindex="0"
      @scroll="scroll"
      @pointerdown="touching = true"
      @pointerup="touching = false"
      @touchstart="touching = true"
      @touchend="touching = false"
      @keydown.up="pause"
      @keydown.page-up="pause"
      @wheel="
        (e) => {
          if (e.deltaY < 0) pause()
        }
      "
    >
      <button
        v-if="shown[0]?.seq > 1"
        class="earlier"
        :disabled="loadingHistory"
        @click="browse()"
      >
        <History :size="17" />更早的字幕
      </button>
      <p v-if="!shown.length && !live.partial" class="waiting">
        {{ terminal ? '暂无字幕' : '等待发言' }}
      </p>
      <p
        v-for="row in shown"
        :key="row.seq"
        :class="{ corrected: highlight === row.seq }"
        :data-seq="row.seq"
      >
        <time>{{ formatTime(row.start_ms) }}</time><span>{{ row.text }}</span>
      </p>
      <p v-if="live.partial && !history.length && !terminal" class="partial">
        <LoaderCircle :size="16" /><span>{{ live.partial }}</span>
      </p>
      <button
        v-if="history.length && history[history.length - 1].seq < live.last"
        class="earlier"
        :disabled="loadingHistory"
        @click="browse(true)"
      >
        <ArrowDown :size="17" />后续字幕
      </button>
    </div>
    <p v-if="wakeHint" class="muted">
      此浏览器无法保持常亮，请在设备设置中延长锁屏时间。
    </p>
    <footer class="reader-tools">
      <button
        title="减小字号"
        aria-label="减小字号"
        :disabled="size <= 18"
        @click="size -= 2"
      >
        <Minus :size="20" />
      </button>
      <span>{{ size }}</span>
      <button
        title="增大字号"
        aria-label="增大字号"
        :disabled="size >= (screen ? 88 : 48)"
        @click="size += 2"
      >
        <Plus :size="20" />
      </button>
      <button
        v-if="!terminal"
        title="保持屏幕常亮"
        aria-label="保持屏幕常亮"
        :aria-pressed="awake"
        @click="awake ? releaseWake() : wake()"
      >
        <Sun :size="19" />
      </button>
      <button v-if="follow && !terminal" class="follow" @click="pause">
        <Pause :size="17" />暂停跟随
      </button>
      <button v-if="!follow" class="follow latest" @click="resume">
        <ArrowDown :size="17" />回到最新{{
          live.last > seen ? ' · ' + (live.last - seen) : ''
        }}
      </button>
    </footer>
    <video
      ref="video"
      class="wake-video"
      muted
      playsinline
      aria-hidden="true"
    ></video>
  </main>
</template>
