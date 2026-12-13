<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { NButton, NPopconfirm } from 'naive-ui'
import { Activity, Save, Trash2 } from '@lucide/vue'
import { streamIssues } from '../stores/live'
import { useApi } from '../api'
import { errorMessage } from '../api/errors'

const api = useApi()
const endpoint = '/admin/settings/audio-source'
const config = ref<{
  configured: boolean
  protocol?: string
  channel?: number
}>()
const address = ref('')
const channel = ref<number | null>(null)
const busy = ref(false)
const error = ref('')
const result = ref('')
const testing = ref(false)
async function test() {
  if (busy.value || testing.value) return
  testing.value = true
  result.value = error.value = ''
  try {
    const { data } = await api.post<{
      ok: boolean
      issue?: keyof typeof streamIssues
      silent?: boolean
    }>(endpoint + '/test', null, { timeout: 20000 })
    if (data.ok)
      result.value = data.silent
        ? '已接通，首帧为静音。'
        : '已接通，收到音频信号。'
    else error.value = streamIssues[data.issue ?? 'no_audio']
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    testing.value = false
  }
}

async function update(action: 'save' | 'remove' | 'read') {
  if (busy.value || testing.value) return
  result.value = ''
  busy.value = true
  error.value = ''
  try {
    if (action === 'save') {
      await api.put(endpoint, {
        url: address.value.trim(),
        channel: channel.value,
      })
      address.value = ''
    } else if (action === 'remove') {
      await api.delete(endpoint)
      address.value = ''
    }
    config.value = (await api.get(endpoint)).data
    channel.value = config.value?.channel ?? null
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
onMounted(() => update('read'))
</script>
<template>
  <form class="admin-pane" @submit.prevent="update('save')">
    <h3>网络音频源</h3>
    <p v-if="config" role="status">
      {{
        config.configured
          ? config.protocol?.toUpperCase() +
            ' · ' +
            (config.channel ? '声道 ' + config.channel : '混合为单声道')
          : '未配置'
      }}
    </p>
    <div class="admin-bar">
      <label style="flex: 1 1 260px"
        >流地址
        <input
          v-model="address"
          type="password"
          required
          maxlength="2048"
          autocomplete="off"
          placeholder="rtsp:// 或 srt://"
        />
      </label>
      <label
        >输入声道
        <select v-model="channel">
          <option :value="null">混合为单声道</option>
          <option v-for="n in 8" :key="n" :value="n">声道 {{ n }}</option>
        </select>
      </label>
      <NButton
        type="primary"
        attr-type="submit"
        :loading="busy"
        :disabled="!address.trim() || testing"
        ><template #icon><Save /></template>保存音频源</NButton
      >
      <NButton
        v-if="config?.configured"
        :loading="testing"
        :disabled="
          busy || !!address.trim() || channel !== (config.channel ?? null)
        "
        @click="test"
        ><template #icon><Activity :size="16" /></template>测试音频源</NButton
      >
      <NPopconfirm v-if="config?.configured" @positive-click="update('remove')">
        <template #trigger
          ><NButton :disabled="busy || testing"
            ><template #icon><Trash2 /></template>移除</NButton
          ></template
        >
        确认移除网络音频源？正在进行的会话将继续使用原地址。
      </NPopconfirm>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="result" role="status">{{ result }}</p>
  </form>
</template>
