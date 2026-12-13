<script setup lang="ts">
import { computed, ref, onMounted, onBeforeUnmount } from 'vue'
import { NButton, NInput } from 'naive-ui'
import { Search, ChevronUp, ChevronDown } from '@lucide/vue'
import { useApi } from '../api'
import { errorMessage } from '../api/errors'
import { useTranscriptsStore } from '../stores/transcripts'

const props = defineProps<{ id: string; initial: string; disabled: boolean }>()
const emit = defineEmits<{
  select: [seq: number | undefined, index: number, term: string]
  loading: [value: boolean]
}>()
const api = useApi()
const records = useTranscriptsStore()
const term = ref(props.initial)
const matches = ref<{ seq: number; count: number }[]>([])
const total = computed(() => matches.value.reduce((sum, m) => sum + m.count, 0))
const current = ref(0)
const pending = ref(false)
const message = ref('')
let closed = false
onBeforeUnmount(() => {
  closed = true
  emit('loading', false)
})
onMounted(() => {
  if (term.value) void search()
})

function reset() {
  matches.value = []
  message.value = ''
  current.value = 0
  emit('select', undefined, 0, '')
}
async function search(direction = 1) {
  const q = term.value.trim()
  if (pending.value || props.disabled || !q) return
  pending.value = true
  emit('loading', true)
  message.value = ''
  try {
    if (!matches.value.length) {
      const { data } = await api.post<{ seq: number; count: number }[]>(
        '/transcripts/' + props.id + '/matches',
        { q },
      )
      if (closed) return
      matches.value = data
    }
    if (!total.value) {
      message.value = '无匹配'
      return
    }
    const next =
      ((current.value + direction - 1 + total.value) % total.value) + 1
    let index = next - 1
    for (const match of matches.value) {
      if (index >= match.count) {
        index -= match.count
        continue
      }
      if (!records.segments.some((s) => s.seq === match.seq)) {
        await records.loadSegments(api, props.id, false, match.seq)
      }
      if (closed) return
      current.value = next
      emit('select', match.seq, index, q)
      break
    }
  } catch (e) {
    message.value = errorMessage(e)
  } finally {
    pending.value = false
    if (!closed) emit('loading', false)
  }
}
</script>
<template>
  <form class="find" role="search" @submit.prevent="search()">
    <NInput
      v-model:value="term"
      :maxlength="255"
      :input-props="{ 'aria-label': '稿内查找' }"
      clearable
      :disabled="pending || disabled"
      placeholder="稿内查找"
      @update:value="reset"
    />
    <span role="status">{{
      message || (total ? current + ' / ' + total : '')
    }}</span>
    <NButton
      v-if="!total"
      attr-type="submit"
      circle
      quaternary
      :loading="pending"
      :disabled="disabled || !term.trim()"
      title="查找"
      aria-label="查找"
      ><Search :size="18"
    /></NButton>
    <template v-else>
      <NButton
        circle
        quaternary
        :disabled="disabled || pending"
        title="上一处"
        aria-label="上一处"
        @click="search(-1)"
        ><ChevronUp :size="18"
      /></NButton>
      <NButton
        circle
        quaternary
        :disabled="disabled || pending"
        title="下一处"
        aria-label="下一处"
        @click="search()"
        ><ChevronDown :size="18"
      /></NButton>
    </template>
  </form>
</template>
<style scoped>
.find {
  position: sticky;
  top: 0;
  background: white;
  display: flex;
  gap: 4px;
  align-items: center;
  padding: 10px 0;
  z-index: 2;
  border-bottom: 1px solid #dbe3e7;
}
.find .n-input {
  flex: 1;
  min-width: 0;
  max-width: 340px;
}
.find span {
  font-size: 13px;
  color: #526773;
  max-width: 32%;
  overflow-wrap: anywhere;
}
</style>
