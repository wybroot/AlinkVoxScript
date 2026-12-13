<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { NButton, NSwitch } from 'naive-ui'
import { Save, RotateCcw } from '@lucide/vue'
import { useApi } from '../api'
import { errorMessage } from '../api/errors'
const api = useApi(),
  path = '/admin/settings'
const limits = {
  storage_quota_gb: '每人配额 (GiB)',
  max_upload_mb: '上传上限 (MiB)',
  file_max_hours: '文件时长上限（小时）',
}
const retention = {
  original_retention_days: '上传原件（天）',
  playback_retention_days: '播放音频及录音（天）',
  export_retention_days: '导出文件（天）',
}
type Policy = Record<
  keyof typeof limits | keyof typeof retention,
  number | null
> & {
  summary_trigger: string
  upload_mode: string
  live_default_save_audio: boolean
  streaming_strategy: string
  login_rate_limit: string
  capture_grace_seconds: number
}
const current = ref<Policy>(),
  draft = ref<Policy>(),
  busy = ref(false),
  error = ref(''),
  saved = ref(false)
const changes = computed(() =>
  Object.fromEntries(
    Object.entries(draft.value || {})
      .map(([k, v]) => [k, v === '' ? null : v] as const)
      .filter(([k, v]) => current.value?.[k as keyof Policy] !== v),
  ),
)
const dirty = computed(() => Object.keys(changes.value).length > 0)
async function sync(save = false) {
  if (busy.value) return
  if (
    save &&
    Object.keys(changes.value).some(
      (k) =>
        k in retention &&
        Number(changes.value[k]) < Number(current.value?.[k as keyof Policy]),
    ) &&
    !window.confirm(
      '缩短留存会使已有文件提前到期，定时清理后无法恢复。确认保存？',
    )
  )
    return
  busy.value = true
  error.value = ''
  saved.value = false
  try {
    const { data } = save
      ? await api.patch<Policy>(path, changes.value)
      : await api.get<Policy>(path)
    current.value = data
    draft.value = { ...data }
    saved.value = save
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
onMounted(() => sync())
</script>
<template>
  <form class="admin-pane" @submit.prevent="sync(true)">
    <template v-if="draft">
      <h3>上传与配额</h3>
      <div class="fields">
        <label v-for="(title, k) in limits" :key="k"
          >{{ title
          }}<input
            v-model.number="draft[k]"
            type="number"
            :required="k !== 'file_max_hours'"
            :min="k === 'max_upload_mb' ? 1 : 0.000001"
            :step="k === 'max_upload_mb' ? 1 : 'any'"
            placeholder="不限"
        /></label>
        <label
          >上传方式<select v-model="draft.upload_mode">
            <option value="direct">直传</option>
            <option value="proxy">服务器转存</option>
          </select></label
        >
      </div>
      <h3>文件留存</h3>
      <div class="fields">
        <label v-for="(title, k) in retention" :key="k"
          >{{ title
          }}<input
            v-model.number="draft[k]"
            type="number"
            required
            min="0"
            max="36500"
        /></label>
      </div>
      <h3>摘要、实时与登录</h3>
      <div class="fields">
        <label
          >默认摘要<select v-model="draft.summary_trigger">
            <option value="manual">手动生成</option>
            <option value="auto">自动生成</option>
          </select></label
        >
        <label
          >实时识别策略<select v-model="draft.streaming_strategy">
            <option value="fixed_window">固定窗口</option>
            <option value="local_agreement">局部一致</option>
          </select></label
        >
        <label
          >重连宽限（秒）<input
            v-model.number="draft.capture_grace_seconds"
            type="number"
            min="1"
            max="300"
            required
        /></label>
        <label
          >登录失败限制（次数/分钟）<input
            v-model.trim="draft.login_rate_limit"
            pattern="[1-9][0-9]{0,2}/[1-9][0-9]{0,2}min"
            title="例如 5/5min"
            required
        /></label>
        <label
          >默认保留实时录音<NSwitch
            v-model:value="draft.live_default_save_audio"
            aria-label="默认保留实时录音"
        /></label>
      </div>
    </template>
    <p v-if="error" role="alert">{{ error }}</p>
    <div class="admin-bar">
      <NButton
        v-if="draft"
        attr-type="submit"
        type="primary"
        :disabled="!dirty"
        :loading="busy"
        ><template #icon><Save /></template>保存设置</NButton
      ><NButton :disabled="busy" @click="sync()"
        ><template #icon><RotateCcw /></template>重新加载</NButton
      ><span v-if="saved && !dirty" role="status">已保存</span>
    </div>
  </form>
</template>
<style scoped>
.fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 215px), 1fr));
  gap: 18px;
  margin: 12px 0 24px;
}
.fields label {
  align-content: start;
}
h3:first-child {
  margin-top: 0;
}
</style>
