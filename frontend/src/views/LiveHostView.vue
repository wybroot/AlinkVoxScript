<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, nextTick, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import {
  NButton,
  NInput,
  NPopconfirm,
  NQrCode,
  NSelect,
  NSwitch,
  useMessage,
} from 'naive-ui'
import {
  Mic,
  Headphones,
  Square,
  Copy,
  Radio,
  ArrowLeft,
  AudioLines,
  RefreshCw,
  X,
} from '@lucide/vue'
import { useApi } from '../api'
import { errorMessage } from '../api/errors'
import { useAuthStore } from '../stores/auth'
import { streamIssues, useLiveStore, type LiveInfo } from '../stores/live'
import { useLiveSocket } from '../lib/useLiveSocket'
import { inputDevices, microphone, microphoneError } from '../lib/microphone'
import { inputHealth } from '../lib/inputHealth'
import { formatTime } from '../lib/player'
import VoxBrand from '../components/VoxBrand.vue'
import './live.css'
const api = useApi(),
  route = useRoute(),
  router = useRouter(),
  auth = useAuthStore(),
  live = useLiveStore(),
  toast = useMessage()
const title = ref(''),
  language = ref('zh'),
  save = ref(true),
  diarize = ref(false),
  grace = ref(30),
  device = ref(''),
  folder = ref<string | null>(null)
const devices = ref([{ label: '系统默认麦克风', value: '' }]),
  folders = ref<{ label: string; value: string }[]>([])
const inputKey = 'live.input.' + auth.session?.user.id
const inputRequest = ref<AbortController>()
let savedName = ''
function rememberInput(id: string, name: string) {
  savedName = name
  try {
    if (id) sessionStorage.setItem(inputKey, JSON.stringify({ id, name }))
    else sessionStorage.removeItem(inputKey)
  } catch {
    // Storage may be disabled; the current selection still works.
  }
}
const error = ref(''),
  setupError = ref(''),
  initializing = ref(false),
  connectionError = ref(''),
  busy = ref(false),
  seconds = ref(0),
  meter = ref<number[]>(Array(60).fill(0))
const list = ref<HTMLElement>(),
  info = ref<LiveInfo>(),
  recording = ref(false),
  hidden = ref(false)
const audience = computed(
  () => location.origin + '/live/' + live.active + '/view',
)
const active = computed(() => ['live', 'ending'].includes(live.status))
const network = ref(false)
const testing = ref(false),
  switching = ref(false),
  micName = ref(''),
  micError = ref(''),
  micLevel = ref(0)
const monitor = inputHealth()
const inputMessages = {
  ok: '',
  muted: '浏览器报告麦克风已静音。',
  silent: '连续 5 秒输入为零，请检查麦克风静音键和系统输入音量。',
  stalled: '麦克风已停止输出音频，请重新打开设备。',
}
const inputState = ref<keyof typeof inputMessages>('ok')
const receiptStalled = ref(false)
// Keep at most five seconds of test PCM in memory, never in the upload queue.
const testFrames: ArrayBuffer[] = []
const canReplay = ref(false)
const replaying = ref(false)
let playback: AudioContext | undefined
function clearPreview() {
  testFrames.length = 0
  canReplay.value = false
  if (playback) void playback.close()
  playback = undefined
  replaying.value = false
}
function replayTest() {
  if (replaying.value) return clearPreview()
  if (!testing.value || !testFrames.length) return
  const frames = testFrames.slice()
  release()
  try {
    const context = new AudioContext()
    playback = context
    replaying.value = true
    const buffer = context.createBuffer(1, frames.length * 320, 16000)
    const channel = buffer.getChannelData(0)
    let offset = 0
    for (const frame of frames)
      for (const sample of new Int16Array(frame))
        channel[offset++] = sample / 32768
    const source = context.createBufferSource()
    source.buffer = buffer
    source.connect(context.destination)
    source.onended = () => {
      if (playback === context) clearPreview()
    }
    source.start()
  } catch {
    clearPreview()
    micError.value = '试音回放失败，请检查浏览器音频输出。'
  }
}
let monitorTimer = 0
function resetMonitor() {
  clearPreview()
  clearInterval(monitorTimer)
  monitor.reset(performance.now())
  inputState.value = 'ok'
  receiptStalled.value = false
  micLevel.value = 0
  meter.value.fill(0)
}
function watchInput() {
  resetMonitor()
  monitorTimer = window.setInterval(() => {
    if (!mic) return
    inputState.value = monitor.status(performance.now(), mic.muted)
    if (inputState.value !== 'ok') {
      micLevel.value = 0
      meter.value.fill(0)
    }
  }, 500)
}
const browserInput = computed(() => !network.value && device.value !== 'agent')
const insecure = !window.isSecureContext
const httpsPort = import.meta.env.VITE_LAN_HTTPS_PORT
const secureUrl =
  'https://' +
  location.hostname +
  (httpsPort ? ':' + httpsPort : '') +
  location.pathname
const micSupported =
  !insecure &&
  !!navigator.mediaDevices?.getUserMedia &&
  !!window.AudioWorkletNode
const agent = computed(() => info.value?.source_type === 'agent')
const agentToken = ref('')
const server = location.origin
const engine = ref<string | null>(null)
const engines = ref<
  {
    id: string
    name: string
    provider: string
    is_default: boolean
    cantonese: boolean
  }[]
>([])
const chosen = computed(() =>
  engines.value.find((e) =>
    engine.value ? e.id === engine.value : e.is_default,
  ),
)
const hotwords = ref<string[]>([])
const languages = computed(() => [
  { label: '中文', value: 'zh' },
  { label: '英语', value: 'en' },
  ...(chosen.value?.cantonese ? [{ label: '粤语', value: 'yue' }] : []),
])
watch(chosen, (e) => {
  if (!e?.cantonese && language.value === 'yue') language.value = 'zh'
  if (e?.provider === 'mock_asr') hotwords.value = []
})
const streaming = computed(() => info.value?.source_type === 'stream')
const streamLabels = {
  connecting: '正在连接网络流',
  receiving: '网络流采集中',
  reconnecting: '网络流重连中',
}
let mic: Awaited<ReturnType<typeof microphone>> | undefined,
  token = '',
  timer = 0,
  frames = 0,
  checking = 0,
  stopPending = false,
  stopSentAt = 0,
  disposed = false
let wake: WakeLockSentinel | undefined
const pending: ArrayBuffer[] = []
function refreshWake() {
  hidden.value = document.hidden
  if (
    !hidden.value &&
    recording.value &&
    navigator.wakeLock &&
    (!wake || wake.released)
  )
    void navigator.wakeLock
      .request('screen')
      .then((lock) => {
        if (disposed || !recording.value) void lock.release()
        else wake = lock
      })
      .catch(() => {})
}
function release() {
  inputRequest.value?.abort()
  testing.value = false
  micName.value = ''
  resetMonitor()
  recording.value = false
  token = ''
  mic?.close()
  mic = undefined
  pending.length = 0
  void wake?.release()
}
watch(network, () => {
  inputRequest.value?.abort()
  clearPreview()
  if (testing.value) release()
  micError.value = ''
})
async function openMic(id = device.value) {
  micError.value = ''
  const previous = mic
  const wasTesting = testing.value
  const request = new AbortController()
  inputRequest.value = request
  let ready = false
  try {
    const next = await microphone(
      id,
      request.signal,
      (pcm) => {
        if (ready && mic === next) frame(pcm)
      },
      () => {
        if (mic !== next) return
        micError.value = '麦克风已断开，已暂停拾音。请重新接入或选择其他设备。'
        mic.close()
        mic = undefined
        micName.value = ''
        resetMonitor()
        testing.value = false
        enumerate()
      },
    )
    if (disposed || request.signal.aborted) {
      next.close()
      return false
    }
    mic?.close()
    mic = next
    ready = true
    testing.value = wasTesting
    micError.value = ''
    device.value = id
    rememberInput(id, next.name)
    watchInput()
    micName.value = mic.name || '系统默认麦克风'
    void loadInputs()
    return true
  } catch (cause) {
    if (request.signal.aborted) return false
    micError.value =
      microphoneError(cause) +
      (mic && mic === previous ? ' 仍使用原设备：' + micName.value : '')
    return false
  } finally {
    inputRequest.value = undefined
  }
}
async function selectInput(id: string) {
  if (busy.value || switching.value) return
  micError.value = ''
  if (id === 'agent' || (!testing.value && !recording.value)) {
    clearPreview()
    if (testing.value) release()
    savedName = ''
    device.value = id
    return
  }
  switching.value = true
  try {
    await openMic(id)
  } finally {
    switching.value = false
  }
}
async function testMic() {
  if (busy.value) return
  clearPreview()
  if (testing.value) {
    release()
    return
  }
  busy.value = true
  try {
    testing.value = await openMic()
  } finally {
    busy.value = false
  }
}
async function check() {
  if (disposed || !live.active) return
  const request = ++checking
  clearTimeout(timer)
  try {
    const { data } = await api.get<LiveInfo>('/live-sessions/' + live.active)
    if (disposed || request !== checking) return
    info.value = data
    if (stopPending && data.status === 'live') {
      // Leave buffered PCM and its ordered WebSocket stop time to reach the server.
      if (socket.connected.value && Date.now() - stopSentAt < 5000) {
        timer = window.setTimeout(check, 800)
        return
      }
      await api.post('/live-sessions/' + live.active + '/stop')
      data.status = 'ending'
    }
    if (disposed || request !== checking) return
    stopPending = false
    live.status = data.status
    connectionError.value = ''
    if (recording.value && socket.connected.value)
      receiptStalled.value = monitor.receipt(data.received_ms ?? 0)
    if (data.status === 'ending') {
      release()
      socket.stop()
    }
    if (data.capture_connected || data.status !== 'live') agentToken.value = ''
    if (!recording.value && data.status === 'live') {
      seconds.value = Math.floor((data.received_ms ?? 0) / 1000)
      await live.sync(api)
    }
    if (data.status === 'ended') {
      release()
      socket.stop()
      await router.replace('/transcripts/' + data.transcript_id)
      return
    }
    if (data.status === 'failed') {
      release()
      socket.stop()
      error.value = '会话已中断，已确认的文字仍然保留。'
      await live.sync(api)
      return
    }
  } catch (e) {
    if (request === checking) connectionError.value = errorMessage(e)
  }
  if (!disposed && active.value && request === checking) {
    clearTimeout(timer)
    timer = window.setTimeout(
      check,
      connectionError.value
        ? 3000
        : live.status === 'ending' || streaming.value || agent.value
          ? 800
          : 5000,
    )
  }
}
const socket = useLiveSocket({
  url: () => '/ws/capture/' + live.active,
  protocols: () => ['pcm.v1', 'capture.' + token],
  receive(e) {
    live.receive(e)
    if (e.type === 'state' && e.status === 'live') {
      socket.send(
        JSON.stringify({
          type: 'start',
          source_type: 'browser',
          device_name: mic?.name || '麦克风',
        }),
      )
      while (pending.length && sendFrame(pending[0])) pending.shift()
      void live.sync(api).catch(() => {})
    }
    if (e.type === 'state' && e.status !== 'live') {
      release()
      void check()
    }
  },
  disconnected(code, elapsed) {
    if (!recording.value || live.status !== 'live') return false
    live.partial = ''
    if (
      [4001, 4009, 4010, 4011].includes(code) ||
      elapsed >= grace.value * 1000
    ) {
      release()
      error.value =
        code === 4001 || code === 4009
          ? '当前页面已停止采集，请核对其他设备的接入状态。'
          : '采集已断开，请检查会话或重新接入。'
      void check()
      return false
    }
    return true
  },
})
function sendFrame(pcm: ArrayBuffer) {
  if (!socket.send(pcm)) return false
  monitor.sent(pcm.byteLength)
  return true
}
function frame(pcm: ArrayBuffer) {
  const samples = new Int16Array(pcm)
  let peak = 0
  for (const n of samples) peak = Math.max(peak, Math.abs(n))
  monitor.frame(performance.now(), peak)
  if (testing.value) {
    testFrames.push(pcm)
    if (testFrames.length > 250) testFrames.shift()
    canReplay.value = true
    micLevel.value = Math.max(
      micLevel.value * 0.9,
      Math.round(Math.sqrt(peak / 32768) * 100),
    )
  }
  if (!recording.value) return
  seconds.value = Math.floor(++frames / 50)
  if (frames % 3 === 0)
    meter.value = [
      ...meter.value.slice(1),
      Math.min(1, Math.sqrt(peak / 32768) * 1.5),
    ]
  if (socket.connected.value && !pending.length && sendFrame(pcm)) return
  pending.push(pcm)
  if (socket.connected.value)
    while (pending.length && sendFrame(pending[0])) pending.shift()
  if (pending.length > grace.value * 50) {
    error.value = `网络中断超过 ${grace.value} 秒，已停止采集。`
    release()
    socket.stop()
    void check()
  }
}
let scan = 0
async function loadInputs(signal?: AbortSignal) {
  const current = ++scan
  try {
    const entries = await inputDevices(signal, !!signal && !mic)
    if (disposed || current !== scan || signal?.aborted) return
    if (signal && !entries.length)
      micError.value = '未发现可选输入设备，请检查系统音频输入和浏览器权限。'
    const selected = device.value
    if (
      selected &&
      selected !== 'agent' &&
      !entries.some((d) => d.value === selected)
    ) {
      // Temporary browser permissions can rotate IDs across page loads.
      const matches = savedName
        ? entries.filter((d) => d.name === savedName)
        : []
      if (!mic && savedName && matches.length === 1)
        device.value = matches[0].value
      else
        entries.push({
          value: selected,
          name: '',
          label:
            matches.length > 1
              ? '存在同名设备，请重新选择'
              : '已选设备未检测到',
        })
    }
    devices.value = [{ label: '系统默认麦克风', value: '' }, ...entries]
  } catch (e) {
    if (!disposed && current === scan && !signal?.aborted)
      micError.value = signal
        ? microphoneError(e)
        : '读取输入设备列表失败，请重新刷新。'
  }
}
function enumerate() {
  if (!inputRequest.value) void loadInputs()
}
async function discover() {
  if (busy.value || switching.value) return
  switching.value = true
  micError.value = ''
  const request = new AbortController()
  inputRequest.value = request
  try {
    await loadInputs(request.signal)
  } finally {
    inputRequest.value = undefined
    switching.value = false
  }
}
async function start() {
  if (busy.value || switching.value) return
  clearPreview()
  const useAgent = !network.value && (device.value === 'agent' || agent.value)
  busy.value = true
  error.value = ''
  try {
    if (!network.value && !useAgent) {
      if (!micSupported || (!mic && !(await openMic()))) return
      testing.value = false
    }
    if (disposed) {
      release()
      return
    }
    const resume = live.status === 'live'
    if (resume && !useAgent) {
      const { data } = await api.get<LiveInfo>('/live-sessions/' + live.active)
      if (
        disposed ||
        data.status !== 'live' ||
        (data.capture_connected && !info.value?.capture_connected)
      ) {
        release()
        void check()
        return
      }
      frames = Math.floor((data.received_ms ?? 0) / 20)
      seconds.value = Math.floor(frames / 50)
    }
    if (!resume) {
      const { data } = await api.post<LiveInfo>('/live-sessions', {
        title: title.value.trim(),
        save_audio: save.value,
        diarize: save.value && diarize.value,
        language: language.value,
        engine_id: engine.value,
        hotwords: hotwords.value,
        folder_id: folder.value,
      })
      live.open(data.id)
      info.value = data
    }
    if (network.value) {
      const { data } = await api.post<LiveInfo>(
        '/live-sessions/' + live.active + '/start-stream',
      )
      if (disposed) return
      info.value = data
      live.status = data.status
      await router.replace('/live/' + live.active)
      void check()
      return
    }
    const { data } = await api.post(
      '/live-sessions/' +
        live.active +
        (resume ? '/rotate-capture-token' : '/start'),
      null,
      { params: { source_type: useAgent ? 'agent' : 'browser' } },
    )
    token = data.capture_token
    live.status = 'live'
    if (disposed) {
      await api.post('/live-sessions/' + live.active + '/stop')
      return
    }
    if (useAgent) {
      agentToken.value = token
      token = ''
      if (info.value) info.value.source_type = 'agent'
      await router.replace('/live/' + live.active)
      void check()
      return
    }
    if (info.value) info.value.source_type = 'browser'
    recording.value = true
    refreshWake()
    await router.replace('/live/' + live.active)
    socket.connect()
    void check()
  } catch (e) {
    error.value =
      mic || network.value || useAgent
        ? errorMessage(e)
        : '无法使用麦克风，请检查浏览器权限、输入设备和安全连接。'
    release()
  } finally {
    busy.value = false
  }
}
async function stop() {
  if (busy.value) return
  busy.value = true
  ++checking
  clearTimeout(timer)
  try {
    await mic?.drain()
    const sent = socket.connected.value && socket.send('{"type":"stop"}')
    release()
    if (!sent) await api.post('/live-sessions/' + live.active + '/stop')
    stopPending = sent
    stopSentAt = Date.now()
    live.status = 'ending'
    agentToken.value = ''
    clearTimeout(timer)
    timer = window.setTimeout(check, 800)
  } catch (e) {
    error.value = errorMessage(e)
    void check()
  } finally {
    busy.value = false
  }
}
async function copy() {
  try {
    await navigator.clipboard.writeText(audience.value)
    toast.success('观众链接已复制')
  } catch {
    toast.warning('请长按观众链接复制')
  }
}
function leave(e: BeforeUnloadEvent) {
  if (recording.value) {
    e.preventDefault()
    e.returnValue = ''
  }
}
onBeforeRouteLeave(
  () => !recording.value || window.confirm('离开将中断采集，确定离开？'),
)
watch(
  () => [live.last, live.rows.at(-1)?.end_ms, live.partial],
  async () => {
    await nextTick()
    if (list.value) list.value.scrollTop = list.value.scrollHeight
  },
)
interface Folder {
  id: string
  name: string
  children: Folder[]
}
function flatten(nodes: Folder[], prefix = '') {
  for (const node of nodes) {
    folders.value.push({ label: prefix + node.name, value: node.id })
    flatten(node.children, prefix + node.name + ' / ')
  }
}
onMounted(async () => {
  live.open('')
  document.addEventListener('visibilitychange', refreshWake)
  window.addEventListener('beforeunload', leave)
  navigator.mediaDevices?.addEventListener('devicechange', enumerate)
  try {
    const saved = JSON.parse(sessionStorage.getItem(inputKey) || 'null')
    if (typeof saved?.id === 'string' && saved.id && saved.id !== 'agent') {
      device.value = saved.id
      savedName = typeof saved.name === 'string' ? saved.name : ''
      devices.value.push({ label: '上次使用的麦克风', value: saved.id })
    }
  } catch {
    // No saved device when storage is unavailable.
  }
  enumerate()
  await initialize()
})
async function initialize() {
  if (initializing.value || disposed) return
  initializing.value = true
  setupError.value = ''
  const id = String(route.params.id)
  try {
    const [defaults, session, tree, available] = await Promise.all([
      api.get('/live-sessions/defaults'),
      id !== 'new' ? api.get<LiveInfo>('/live-sessions/' + id) : null,
      id === 'new' ? api.get<Folder[]>('/folders') : null,
      id === 'new' ? api.get('/live-sessions/engines') : null,
    ])
    if (disposed) return
    grace.value = defaults.data.capture_grace_seconds ?? 30
    save.value = defaults.data.save_audio
    if (session) {
      const { data } = session
      if (data.host_id !== auth.session?.user.id) {
        await router.replace('/live/' + id + '/view')
        return
      }
      live.open(id)
      title.value = data.title
      info.value = data
      live.status = data.status
      void check()
    } else if (tree && available) {
      folders.value = []
      flatten(tree.data)
      engines.value = available.data
    }
  } catch (e) {
    setupError.value = errorMessage(e)
  } finally {
    initializing.value = false
  }
}
onBeforeUnmount(() => {
  disposed = true
  ++checking
  agentToken.value = ''
  release()
  clearTimeout(timer)
  window.removeEventListener('beforeunload', leave)
  document.removeEventListener('visibilitychange', refreshWake)
  navigator.mediaDevices?.removeEventListener('devicechange', enumerate)
})
</script>
<template>
  <main class="studio">
    <header class="live-nav workbench-header">
      <VoxBrand />
      <RouterLink to="/"><ArrowLeft :size="18" />返回工作台</RouterLink>
    </header>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <div
      v-if="
        browserInput &&
        !streaming &&
        !agent &&
        !micSupported &&
        live.status !== 'failed'
      "
      class="stream-issue"
      role="alert"
    >
      <template v-if="insecure"
        >当前 HTTP 地址不能调用麦克风。
        <a :href="secureUrl">切换到 HTTPS</a>
        <a v-if="httpsPort" href="/lan/voxs-dev.crt" download>下载开发证书</a>
      </template>
      <template v-else
        >当前浏览器不支持网页拾音，请使用支持麦克风和 AudioWorklet
        的浏览器。</template
      >
    </div>
    <div v-if="inputRequest" class="mic-check" role="status">
      正在等待麦克风响应
      <NButton size="small" @click="inputRequest.abort()">
        <template #icon><X /></template>取消等待
      </NButton>
    </div>
    <p v-if="micError" role="alert" class="error">
      {{ micError }}
    </p>
    <p v-if="setupError" role="alert" class="error">
      {{ setupError }}
      <NButton size="small" @click="initialize">重新加载主持台</NButton>
    </p>
    <p v-if="initializing && !info" role="status">正在加载主持台…</p>
    <p v-if="connectionError" role="status" class="error">
      {{ connectionError }}
      <NButton size="small" @click="check">重新同步</NButton>
    </p>
    <RouterLink
      v-if="live.status === 'failed' && info?.transcript_id"
      :to="'/transcripts/' + info.transcript_id"
      >查看已保存文字稿</RouterLink
    >
    <form
      v-if="
        !initializing &&
        !setupError &&
        !active &&
        live.status === 'idle' &&
        route.params.id === 'new'
      "
      class="setup"
      @submit.prevent="start"
    >
      <h1><Radio :size="24" />新建实时转写</h1>
      <label
        >会话标题<NInput
          v-model:value="title"
          placeholder="例如：产品周会"
          :maxlength="255"
          :input-props="{ 'aria-label': '会话标题' }"
      /></label>
      <div v-if="auth.session?.user.role === 'admin'" class="switch-line">
        <span>网络音频源</span
        ><NSwitch
          v-model:value="network"
          :disabled="busy"
          aria-label="网络音频源"
        />
      </div>
      <div v-if="!network" class="mic-setup">
        <label
          >输入设备<NSelect
            :value="device"
            :disabled="busy || switching"
            :options="[...devices, { label: '本地采集 Agent', value: 'agent' }]"
            @update:value="selectInput"
        /></label>
        <div v-if="browserInput && micSupported" class="mic-check">
          <NButton :disabled="busy || switching" @click="testMic">
            <template #icon><Square v-if="testing" /><Mic v-else /></template>
            {{ testing ? '停止试音' : '麦克风试音' }}
          </NButton>
          <NButton
            v-if="testing || replaying"
            :disabled="busy || switching || (!canReplay && !replaying)"
            title="回听前停止拾音，最多播放最近 5 秒"
            @click="replayTest"
          >
            <template #icon
              ><Square v-if="replaying" /><Headphones v-else
            /></template>
            {{ replaying ? '停止回听' : '回听试音' }}
          </NButton>
          <NButton
            :loading="switching"
            :disabled="busy"
            title="授权并刷新输入设备"
            aria-label="刷新输入设备"
            @click="discover"
          >
            <template #icon><RefreshCw /></template>刷新设备
          </NButton>
          <div v-if="testing" class="mic-reading">
            <span>{{ micName }}</span>
            <meter
              aria-label="输入电平"
              min="0"
              max="100"
              :value="micLevel"
            ></meter>
          </div>
        </div>
        <p
          v-if="testing && inputState !== 'ok'"
          role="status"
          class="stream-issue"
        >
          {{ inputMessages[inputState] }}
        </p>
      </div>
      <label
        v-if="
          engines.length > 1 || engines.some((e) => e.provider === 'funasr')
        "
      >
        识别引擎<NSelect
          v-model:value="engine"
          clearable
          placeholder="系统默认"
          :options="engines.map((e) => ({ label: e.name, value: e.id }))"
        />
      </label>
      <label v-if="chosen && chosen.provider !== 'mock_asr'"
        >会议热词
        <NSelect
          v-model:value="hotwords"
          tag
          multiple
          filterable
          :max-tag-count="4"
          :options="[]"
          placeholder="添加专有名词"
        />
      </label>
      <div class="settings">
        <label
          >识别语言<NSelect v-model:value="language" :options="languages"
        /></label>
        <label
          >归档文件夹<NSelect
            v-model:value="folder"
            clearable
            placeholder="我的转写"
            :options="folders"
        /></label>
      </div>
      <div class="switch-line">
        <span>保留录音供回放</span
        ><NSwitch v-model:value="save" aria-label="保留录音供回放" />
      </div>
      <div class="switch-line">
        <span>会后区分说话人</span>
        <NSwitch
          :value="save && diarize"
          :disabled="!save"
          aria-label="会后区分说话人"
          @update:value="diarize = $event"
        />
      </div>
      <NButton
        block
        type="primary"
        size="large"
        attr-type="submit"
        :loading="busy"
        :disabled="
          (browserInput && !micSupported) ||
          switching ||
          !title.trim() ||
          hotwords.length > 16 ||
          hotwords.some((w) => !w.trim() || w.length > 32)
        "
        ><template #icon><Mic /></template>开始转写</NButton
      >
    </form>
    <template v-else-if="info">
      <div class="page-heading">
        <h1>{{ title }}</h1>
        <NButton
          v-if="active"
          type="error"
          :loading="busy || live.status === 'ending'"
          @click="stop"
          ><template #icon><Square :size="16" /></template
          >{{ live.status === 'ending' ? '正在归档' : '结束会话' }}</NButton
        >
      </div>
      <div class="console-layout">
        <section>
          <div class="transport">
            <Radio :size="19" /><strong>{{
              live.status === 'failed'
                ? '已中断'
                : live.status === 'ending'
                  ? '收尾中'
                  : streaming
                    ? streamLabels[info.stream_status ?? 'connecting']
                    : agent
                      ? info.capture_connected
                        ? 'Agent 已连接'
                        : info.received_ms
                          ? 'Agent 等待重连'
                          : '等待 Agent 接入'
                      : recording
                        ? !micName ||
                          inputState === 'stalled' ||
                          inputState === 'muted'
                          ? '拾音已暂停'
                          : socket.connected.value
                            ? '采集中'
                            : '正在连接'
                        : info.capture_connected
                          ? '其他页面正在采集'
                          : '等待接入'
            }}</strong>
            <div
              v-if="!streaming && !agent"
              class="meter"
              aria-label="麦克风波形"
            >
              <i
                v-for="(v, i) in meter"
                :key="i"
                :style="{ height: 3 + v * 39 + 'px' }"
              />
            </div>
            <time>{{ formatTime(seconds * 1000) }}</time>
          </div>
          <div
            v-if="
              !streaming && !agent && live.status === 'live' && micSupported
            "
            class="live-input"
          >
            <div class="mic-check">
              <NSelect
                :value="device"
                :disabled="busy || switching"
                :options="devices"
                @update:value="selectInput"
              />
              <NButton
                :loading="switching"
                :disabled="busy"
                title="刷新输入设备"
                aria-label="刷新输入设备"
                @click="discover"
                ><RefreshCw :size="17"
              /></NButton>
              <NButton
                v-if="recording && (!micName || inputState !== 'ok')"
                :disabled="busy || switching"
                @click="selectInput(device)"
                >恢复拾音</NButton
              >
            </div>
            <div v-if="recording" class="input-status">
              <span v-if="micName" role="status">当前拾音：{{ micName }}</span>
              <span v-if="info.received_ms"
                >服务端已接收 {{ formatTime(info.received_ms) }}</span
              >
              <span v-else>等待服务端确认</span>
            </div>
            <p v-if="inputState !== 'ok'" class="stream-issue" role="status">
              {{ inputMessages[inputState] }}
            </p>
            <p
              v-else-if="receiptStalled && socket.connected.value && micName"
              role="status"
              class="stream-issue"
            >
              本机正在发送音频，但服务端接收时长未增加。
            </p>
          </div>
          <p
            v-if="streaming && info.stream_issue && live.status === 'live'"
            role="status"
            class="stream-issue"
          >
            {{ streamIssues[info.stream_issue] }} 每 5 秒自动重试。
          </p>
          <div v-if="agent && live.status === 'live'" class="agent-access">
            <label>服务器地址<NInput readonly :value="server" /></label>
            <label>会话 ID<NInput readonly :value="live.active" /></label>
            <label v-if="agentToken"
              >采集令牌<NInput
                type="password"
                readonly
                show-password-on="click"
                :value="agentToken"
                :input-props="{
                  'aria-label': '采集令牌',
                  autocomplete: 'off',
                }"
            /></label>
            <NPopconfirm v-else @positive-click="start">
              <template #trigger
                ><NButton :loading="busy">重置采集令牌</NButton></template
              >
              旧令牌会立即失效，已连接的 Agent 将断开。确认重置？
            </NPopconfirm>
          </div>
          <template
            v-if="
              !streaming &&
              !agent &&
              !recording &&
              live.status === 'live' &&
              micSupported
            "
          >
            <NPopconfirm
              v-if="info.capture_connected"
              positive-text="确认接管"
              negative-text="取消"
              @positive-click="start"
            >
              <template #trigger
                ><NButton :loading="busy">接管麦克风</NButton></template
              >
              其他页面正在采集。接管后原连接将断开，确认继续？
            </NPopconfirm>
            <NButton v-else :loading="busy" @click="start"
              >重新接入麦克风</NButton
            >
          </template>
          <p v-if="hidden && recording">请保持页面在前台，避免录音中断。</p>
          <div ref="list" class="host-lines">
            <p v-if="!live.rows.length && !live.partial" class="waiting">
              <AudioLines :size="28" />等待发言
            </p>
            <p v-for="row in live.rows" :key="row.seq">
              <time>{{ formatTime(row.start_ms) }}</time>{{ row.text }}
            </p>
            <p v-if="live.partial" class="partial">{{ live.partial }}</p>
          </div>
        </section>
        <aside>
          <h2>观众入场</h2>
          <NQrCode :value="audience" :size="156" /><a
            :href="audience"
            target="_blank"
            rel="noopener"
            >打开观众页</a
          ><NButton @click="copy"
            ><template #icon><Copy /></template>复制观众链接</NButton
          >
          <span class="muted"
            >{{
              info.language === 'zh'
                ? '中文'
                : info.language === 'yue'
                  ? '粤语'
                  : '英语'
            }}
            · {{ info.save_audio ? '保留录音' : '仅保存文字' }}</span
          >
        </aside>
      </div></template
    >
  </main>
</template>
