<script setup lang="ts">
import { ref, computed } from 'vue'
import { NButton, NModal, NSelect, NInput } from 'naive-ui'
import { Speech, Check } from '@lucide/vue'
import type { Detail } from '../api/transcripts'
import { useApi } from '../api'
import { errorMessage, staleTranscript } from '../api/errors'
const props = defineProps<{ detail: Detail }>()
const emit = defineEmits<{ refresh: [] }>()
const api = useApi()
const open = ref(false),
  stale = ref(false),
  busy = ref(false),
  error = ref(''),
  id = ref(''),
  name = ref(''),
  color = ref('')
const options = computed(() =>
  props.detail.speakers.map((s) => ({
    value: s.id,
    label: s.display_name ? s.display_name + ' · ' + s.label : s.label,
  })),
)
const current = computed(() =>
  props.detail.speakers.find((s) => s.id === id.value),
)
function select(idValue: string) {
  id.value = idValue
  name.value = current.value?.display_name || ''
  color.value = current.value?.color || '#0ea5e9'
  error.value = ''
}
async function save() {
  const speaker = current.value
  if (!speaker || busy.value) return
  const patch: { display_name?: string | null; color?: string } = {}
  const display = name.value.trim() || null
  if (display !== speaker.display_name) patch.display_name = display
  if (color.value !== speaker.color) patch.color = color.value
  if (!Object.keys(patch).length) {
    open.value = false
    return
  }
  busy.value = true
  try {
    await api.patch(
      '/transcripts/' + props.detail.id + '/speakers/' + speaker.id,
      patch,
      { params: { base_version: props.detail.current_version } },
    )
    refresh()
  } catch (e) {
    stale.value = staleTranscript(e)
    error.value = stale.value
      ? '稿件或权限已变化，未保存说话人。请加载最新稿后重新核对。'
      : errorMessage(e)
  } finally {
    busy.value = false
  }
}
function show() {
  stale.value = false
  select(props.detail.speakers[0].id)
  open.value = true
}
function refresh() {
  open.value = false
  emit('refresh')
}
</script>
<template>
  <NButton size="small" :disabled="detail.locked" @click="show"
    ><template #icon><Speech :size="16" /></template>说话人</NButton
  >
  <NModal
    v-model:show="open"
    preset="card"
    title="编辑说话人"
    :style="{ width: 'min(420px,95%)' }"
  >
    <form @submit.prevent="save">
      <NSelect
        :value="id"
        :options="options"
        :disabled="busy || stale"
        @update:value="select"
      />
      <label
        >显示名称<NInput
          v-model:value="name"
          :maxlength="64"
          :disabled="busy"
          :placeholder="current?.label"
          clearable
          :input-props="{ 'aria-label': '显示名称' }"
      /></label>
      <label
        >标记颜色<input
          v-model="color"
          type="color"
          aria-label="标记颜色"
          :disabled="busy"
        />{{ color }}</label
      >
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <NButton v-if="stale" @click="refresh">加载最新稿</NButton>
      <NButton v-else type="primary" attr-type="submit" :loading="busy"
        ><template #icon><Check :size="16" /></template>保存说话人</NButton
      >
    </form>
  </NModal>
</template>
<style scoped>
form {
  display: grid;
  gap: 18px;
}
label {
  display: flex;
  align-items: center;
  gap: 12px;
  white-space: nowrap;
}
input {
  border: 0;
  padding: 0;
  background: none;
  cursor: pointer;
}
</style>
