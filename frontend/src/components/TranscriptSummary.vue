<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, computed } from 'vue'
import { NButton, NSelect } from 'naive-ui'
import { Copy, Sparkles } from '@lucide/vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { useApi } from '../api'
import { errorMessage } from '../api/errors'
const props = defineProps<{ id: string; version: number }>()
interface Result {
  id: string
  content_md: string | null
  structured: {
    todos: { task: string; assignee: string | null; due: string | null }[]
    decisions: string[]
    people: string[]
    keywords: string[]
  } | null
  model: string | null
  tokens_in: number | null
  tokens_out: number | null
  created_at: string
  status: string
  template_id: string | null
  source_version: number | null
}
const api = useApi(),
  path = '/transcripts/' + props.id + '/summaries'
const templates = ref<{ name: string; id: string }[]>([]),
  items = ref<Result[]>([])
const template = ref(''),
  selected = ref(''),
  error = ref(''),
  queryError = ref(''),
  templateError = ref(''),
  loading = ref(true),
  busy = ref(false),
  copied = ref(false)
const current = computed(() => items.value.find((x) => x.id === selected.value))
const pending = computed(() =>
  items.value.some((i) => ['running', 'queued'].includes(i.status)),
)
const html = computed(() =>
  DOMPurify.sanitize(
    marked.parse(current.value?.content_md || '', { async: false }),
    {
      ALLOWED_TAGS: [
        'p',
        'strong',
        'em',
        'ol',
        'li',
        'ul',
        'code',
        'pre',
        'blockquote',
        'h1',
        'h2',
        'h3',
        'h4',
        'table',
        'thead',
        'tbody',
        'th',
        'tr',
        'td',
        'br',
        'hr',
      ],
      ALLOWED_ATTR: [],
    },
  ),
)
let timer = 0,
  active = true
async function refresh() {
  clearTimeout(timer)
  loading.value = true
  queryError.value = ''
  try {
    const { data } = await api.get<Result[]>(path)
    if (!active) return
    items.value = data
    if (!current.value) selected.value = data[0]?.id || ''
    if (pending.value) timer = window.setTimeout(refresh, 1500)
  } catch (e) {
    queryError.value = errorMessage(e)
  } finally {
    loading.value = false
  }
}
async function loadTemplates() {
  templateError.value = ''
  try {
    templates.value = (await api.get('/summary-templates')).data
    template.value = templates.value[0]?.id || ''
  } catch (e) {
    templateError.value = errorMessage(e)
  }
}
onMounted(() => {
  void loadTemplates()
  void refresh()
})
onBeforeUnmount(() => {
  active = false
  clearTimeout(timer)
})
async function generate() {
  if (busy.value || loading.value || pending.value || queryError.value) return
  busy.value = true
  error.value = ''
  copied.value = false
  try {
    await api.post(path, { template_id: template.value })
    if (!active) return
    selected.value = ''
    await refresh()
  } catch (e) {
    error.value = errorMessage(e)
    if (active) await refresh()
  } finally {
    busy.value = false
  }
}
async function copy() {
  try {
    await navigator.clipboard.writeText(current.value?.content_md || '')
    copied.value = true
  } catch {
    error.value = '无法访问剪贴板，请手动复制。'
  }
}
</script>
<template>
  <details class="summary">
    <summary>会议摘要</summary>
    <div class="tools">
      <NSelect
        v-model:value="template"
        class="choose"
        :options="templates.map((t) => ({ label: t.name, value: t.id }))"
      />
      <NButton
        type="primary"
        :disabled="!template || loading || pending || !!queryError"
        :loading="busy"
        @click="generate"
        ><template #icon><Sparkles :size="16" /></template>生成摘要</NButton
      >
    </div>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <p v-if="templateError" role="alert" class="error">
      模板加载失败。{{ templateError }}
      <NButton size="small" @click="loadTemplates">重新加载模板</NButton>
    </p>
    <p v-if="queryError" role="alert" class="error">
      摘要状态未更新。{{ queryError }}
      <NButton size="small" @click="refresh">重试查询</NButton>
    </p>
    <NSelect
      v-if="items.length > 1"
      v-model:value="selected"
      :options="
        items.map((i) => ({
          value: i.id,
          label:
            (templates.find((t) => t.id === i.template_id)?.name ||
              '历史摘要') +
            ' · ' +
            new Date(i.created_at).toLocaleString(),
        }))
      "
      @update:value="copied = false"
    />
    <p v-if="!current" class="muted">
      {{ loading ? '正在加载摘要…' : queryError ? '' : '暂无摘要' }}
    </p>
    <p v-else-if="current.status === 'failed'" role="alert" class="error">
      摘要生成失败，请检查摘要引擎后重试。
    </p>
    <template v-else-if="current.status !== 'done'">
      <p v-if="!queryError" role="status">
        {{ current.status === 'queued' ? '摘要排队中…' : '正在生成摘要…' }}
      </p>
    </template>
    <template v-else>
      <p v-if="current.source_version == null" class="muted">来源版本未知</p>
      <p v-else-if="current.source_version !== version" role="status">
        摘要基于版本 {{ current.source_version }}，当前稿件为版本
        {{ version }}。
      </p>
      <p v-else class="muted">基于稿件版本 {{ version }}</p>
      <div class="tools muted">
        <span
          >{{ current.model }} · 输入 {{ current.tokens_in ?? '—' }} / 输出
          {{ current.tokens_out ?? '—' }} tokens</span
        >
        <NButton size="small" @click="copy"
          ><template #icon><Copy :size="15" /></template
          >{{ copied ? '已复制' : '复制 Markdown' }}</NButton
        >
      </div>
      <!-- eslint-disable-next-line vue/no-v-html -->
      <article v-html="html" />
      <div v-if="current.structured" class="structured">
        <h4>待办事项</h4>
        <p v-if="!current.structured.todos.length" class="muted">暂无待办</p>
        <ul v-else>
          <li v-for="(todo, i) in current.structured.todos" :key="i">
            {{ todo.task }} · {{ todo.assignee || '待分配' }} ·
            {{ todo.due || '未定期限' }}
          </li>
        </ul>
        <h4>决策</h4>
        <p v-if="!current.structured.decisions.length" class="muted">
          暂无决策
        </p>
        <ul v-else>
          <li v-for="(decision, i) in current.structured.decisions" :key="i">
            {{ decision }}
          </li>
        </ul>
        <p>人员：{{ current.structured.people.join('、') || '无' }}</p>
        <p>关键词：{{ current.structured.keywords.join('、') || '无' }}</p>
      </div>
    </template>
  </details>
</template>
<style scoped>
.structured {
  overflow-wrap: anywhere;
}
summary {
  cursor: pointer;
  font-weight: 600;
}
.tools {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin: 16px 0;
}
.choose {
  width: 200px;
  max-width: 100%;
}
article {
  overflow: auto;
  overflow-wrap: anywhere;
  line-height: 1.8;
}
article :deep(h1),
article :deep(h2) {
  font-size: 19px;
}
</style>
