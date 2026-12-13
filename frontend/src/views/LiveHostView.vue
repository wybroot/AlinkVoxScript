<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, nextTick, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import {
  NButton,
  NInput,
  NQrCode,
  NSelect,
  NSwitch,
  useMessage,
} from 'naive-ui'
import { Mic, Square, Copy, Radio, ArrowLeft, AudioLines } from '@lucide/vue'
import { useApi } from '../api'
import { errorMessage } from '../api/errors'
import { useAuthStore } from '../stores/auth'
import { useLiveStore, type LiveInfo } from '../stores/live'
import { useLiveSocket } from '../lib/useLiveSocket'
import { microphone } from '../lib/microphone'
import { formatTime } from '../lib/player'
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
const error = ref(''),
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
  recording.value = false
  mic?.close()
  mic = undefined
  pending.length = 0
  void wake?.release()
}
async function check() {
  if (disposed || !live.active) return
  try {
    const { data } = await api.get<LiveInfo>('/live-sessions/' + live.active)
    if (disposed) return
    info.value = data
    live.status = data.status
    if (data.source_type === 'stream' && data.status === 'live') {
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
    error.value = errorMessage(e)
  }
  if (!disposed && active.value) {
    clearTimeout(timer)
    timer = window.setTimeout(
      check,
      live.status === 'ending' || streaming.value ? 800 : 5000,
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
      while (pending.length && socket.send(pending[0])) pending.shift()
      void live.sync(api).catch(() => {})
    }
    if (e.type === 'state' && e.status !== 'live') {
      release()
      void check()
    }
  },
  disconnected(code, elapsed) {
    if (!recording.value || live.status !== 'live') return false
    if (
      [4001, 4009, 4010, 4011].includes(code) ||
      elapsed >= grace.value * 1000
    ) {
      release()
      error.value = '采集已断开，请检查会话或重新接入。'
      void check()
      return false
    }
    return true
  },
})
function frame(pcm: ArrayBuffer) {
  if (!recording.value) return
  seconds.value = Math.floor(++frames / 50)
  const samples = new Int16Array(pcm)
  let peak = 0
  for (const n of samples) peak = Math.max(peak, Math.abs(n))
  if (frames % 3 === 0)
    meter.value = [
      ...meter.value.slice(1),
      Math.min(1, Math.sqrt(peak / 32768) * 1.5),
    ]
  if (socket.connected.value && !pending.length && socket.send(pcm)) return
  pending.push(pcm)
  if (socket.connected.value)
    while (pending.length && socket.send(pending[0])) pending.shift()
  if (pending.length > 1500) {
    error.value = `网络中断超过 ${grace.value} 秒，已停止采集。`
    release()
    socket.stop()
    void stop()
  }
}
async function enumerate() {
  const sources = await navigator.mediaDevices?.enumerateDevices()
  devices.value = [
    { label: '系统默认麦克风', value: '' },
    ...(sources || [])
      .filter(
        (d) =>
          d.kind === 'audioinput' && d.deviceId && d.deviceId !== 'default',
      )
      .map((d, i) => ({
        value: d.deviceId,
        label: d.label || '未知设备 ' + (i + 1),
      })),
  ]
}
async function start() {
  busy.value = true
  error.value = ''
  try {
    if (!network.value)
      mic = await microphone(device.value, frame, () => {
        error.value = '麦克风连接已断开。'
        void stop()
      })
    if (disposed) {
      release()
      return
    }
    if (!network.value) void enumerate()
    const resume = live.status === 'live'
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
    )
    token = data.capture_token
    live.status = 'live'
    if (disposed) {
      await api.post('/live-sessions/' + live.active + '/stop')
      return
    }
    recording.value = true
    refreshWake()
    await router.replace('/live/' + live.active)
    socket.connect()
    void check()
  } catch (e) {
    error.value =
      mic || network.value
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
  try {
    await mic?.drain()
    recording.value = false
    if (!(socket.connected.value && socket.send('{"type":"stop"}')))
      await api.post('/live-sessions/' + live.active + '/stop')
    live.status = 'ending'
    release()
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
  void enumerate().catch(() => {})
  const id = String(route.params.id)
  try {
    const defaults = await api.get('/live-sessions/defaults')
    grace.value = defaults.data.capture_grace_seconds
    save.value = defaults.data.save_audio
    if (id !== 'new') {
      const { data } = await api.get<LiveInfo>('/live-sessions/' + id)
      if (data.host_id !== auth.session?.user.id) {
        await router.replace('/live/' + id + '/view')
        return
      }
      live.open(id)
      title.value = data.title
      info.value = data
      live.status = data.status
      await live.sync(api)
      void check()
    } else {
      flatten((await api.get<Folder[]>('/folders')).data)
      engines.value = (await api.get('/live-sessions/engines')).data
    }
  } catch (e) {
    error.value = errorMessage(e)
  }
})
onBeforeUnmount(() => {
  disposed = true
  release()
  clearTimeout(timer)
  window.removeEventListener('beforeunload', leave)
  document.removeEventListener('visibilitychange', refreshWake)
  navigator.mediaDevices?.removeEventListener('devicechange', enumerate)
})
</script>
<template>
  <main class="studio">
    <header class="live-nav">
      <RouterLink to="/"><ArrowLeft :size="18" />返回工作台</RouterLink
      ><strong>声笺 · 实时转写</strong>
    </header>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <form
      v-if="!active && live.status === 'idle' && route.params.id === 'new'"
      class="setup"
      @submit.prevent="start"
    >
      <h1>新建实时转写</h1>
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
      <label v-if="!network"
        >输入设备<NSelect v-model:value="device" :options="devices"
      /></label>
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
                    : recording
                      ? socket.connected.value
                        ? '采集中'
                        : '正在连接'
                      : '等待接入'
            }}</strong>
            <div v-if="!streaming" class="meter" aria-label="麦克风波形">
              <i
                v-for="(v, i) in meter"
                :key="i"
                :style="{ height: 3 + v * 39 + 'px' }"
              />
            </div>
            <time>{{ formatTime(seconds * 1000) }}</time>
          </div>
          <NButton
            v-if="!streaming && !recording && live.status === 'live'"
            @click="start"
            >重新接入麦克风</NButton
          >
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
