<script setup lang="ts">
import { ref, onBeforeUnmount } from 'vue'
import { Download } from '@lucide/vue'
import { NButton, NCheckbox, NModal, NProgress } from 'naive-ui'
import { useApi } from '../api'
import { errorMessage } from '../api/errors'
const props = defineProps<{ id: string }>()
const api = useApi()
const formats = [
  ['md', 'Markdown'],
  ['txt', 'TXT'],
  ['docx', 'Word'],
  ['pdf', 'PDF'],
]
const open = ref(false),
  format = ref('md'),
  timestamps = ref(true),
  speakers = ref(true)
const busy = ref(false),
  progress = ref(0),
  job = ref(''),
  url = ref(''),
  error = ref('')
let timer = 0,
  request = 0,
  active = true
onBeforeUnmount(() => {
  active = false
  clearTimeout(timer)
})
async function status() {
  clearTimeout(timer)
  const check = ++request
  try {
    const { data } = await api.get('/jobs/' + job.value)
    if (!active || check !== request) return
    progress.value = data.progress
    if (data.status === 'done') {
      url.value = data.download_url
      busy.value = false
    } else if (['canceled', 'failed'].includes(data.status)) {
      busy.value = false
      job.value = ''
      error.value = data.status === 'failed' ? '导出失败，请重新生成。' : ''
    } else timer = window.setTimeout(status, 1000)
  } catch (e) {
    if (!active || check !== request) return
    busy.value = false
    url.value = ''
    error.value = errorMessage(e)
  }
}
async function generate() {
  reset()
  busy.value = true
  progress.value = 0
  try {
    const { data } = await api.post('/transcripts/' + props.id + '/export', {
      format: format.value,
      options: {
        include_timestamps: timestamps.value,
        include_speakers: speakers.value,
      },
    })
    job.value = data.job_id
    if (active) await status()
  } catch (e) {
    error.value = errorMessage(e)
    busy.value = false
  }
}
async function cancel() {
  try {
    await api.post('/jobs/' + job.value + '/cancel')
  } catch (e) {
    error.value = errorMessage(e)
  }
  await status()
}
function show() {
  open.value = true
  if (job.value && !busy.value) retryStatus()
}
function retryStatus() {
  busy.value = true
  error.value = ''
  void status()
}
function reset() {
  request++
  url.value = job.value = error.value = ''
}
</script>
<template>
  <NButton size="small" @click="show"
    ><template #icon><Download :size="16" /></template
    >{{ busy ? '导出中' : '导出' }}</NButton
  >
  <NModal
    v-model:show="open"
    preset="card"
    title="导出文稿"
    :style="{ width: 'min(420px,95%)' }"
  >
    <div class="formats">
      <label v-for="[key, title] in formats" :key="key"
        ><input
          v-model="format"
          type="radio"
          :value="key"
          :disabled="busy"
          @change="reset"
        />{{ title }}</label
      >
    </div>
    <div class="options">
      <NCheckbox
        v-model:checked="timestamps"
        :disabled="busy"
        @update:checked="reset"
        >包含时间戳</NCheckbox
      >
      <NCheckbox
        v-model:checked="speakers"
        :disabled="busy"
        @update:checked="reset"
        >包含说话人</NCheckbox
      >
    </div>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <template v-if="busy">
      <NProgress type="line" :percentage="progress" :processing="true" />
      <NButton v-if="job" @click="cancel">取消导出</NButton>
    </template>
    <div v-else-if="url" class="options">
      <NButton tag="a" :href="url" type="primary" @click="open = false"
        >下载文件</NButton
      >
      <NButton @click="generate">重新生成</NButton>
    </div>
    <div v-else-if="job" class="options">
      <NButton type="primary" @click="retryStatus">重试查询</NButton>
      <NButton @click="generate">重新生成</NButton>
    </div>
    <NButton v-else type="primary" @click="generate">生成文件</NButton>
  </NModal>
</template>
<style scoped>
.formats,
.options {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  margin: 6px 0 20px;
}
label {
  display: flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
}
input {
  accent-color: #087660;
  margin: 0;
}
</style>
