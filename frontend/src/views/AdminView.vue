<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { NButton, NModal, NPopconfirm, NTabs, NTabPane, NTag } from 'naive-ui'
import {
  Plus,
  Pencil,
  Trash2,
  Activity,
  Star,
  Power,
  Save,
  AudioLines,
  NotebookText,
} from '@lucide/vue'
import WorkbenchHeader from '../components/WorkbenchHeader.vue'
import AdminUsers from '../components/AdminUsers.vue'
import AdminReport from '../components/AdminReport.vue'
import AdminSettings from '../components/AdminSettings.vue'
import NetworkAudioSource from '../components/NetworkAudioSource.vue'
import './admin.css'
import { useApi } from '../api'
import { errorMessage } from '../api/errors'
type Engine = {
  id: string
  name: string
  kind: string
  provider: string
  config_preview: { base_url?: string; model?: string }
  enabled: boolean
  is_default: boolean
}
type Template = {
  id: string
  name: string
  prompt: string
  output_mode: string
  is_builtin: boolean
}
const providers = [
  ['faster_whisper', 'Faster Whisper'],
  ['funasr', 'FunASR · 实时'],
  ['openai_compat', 'OpenAI 兼容'],
  ['ollama', 'Ollama'],
  ['mock_asr', '模拟识别'],
  ['mock_llm', '模拟摘要'],
]
const api = useApi(),
  tab = ref('engines'),
  engines = ref<Engine[]>([]),
  templates = ref<Template[]>([])
const modal = ref(false),
  error = ref(''),
  busy = ref(false),
  result = ref<Record<string, string>>({})
const isEngine = computed(() => tab.value === 'engines')
const form = ref({
  id: '',
  name: '',
  provider: '',
  prompt: '',
  output_mode: 'md',
  model: '',
  url: '',
  key: '',
})
const remote = computed(() =>
  ['openai_compat', 'ollama', 'funasr'].includes(form.value.provider),
)
const path = () => '/admin/' + tab.value
function edit(row?: Engine | Template) {
  error.value = ''
  const engine = row && 'provider' in row ? row : null
  form.value = {
    id: row?.id || '',
    name: row?.name || '',
    provider: engine?.provider || 'faster_whisper',
    prompt: row && 'prompt' in row ? row.prompt : '',
    output_mode: row && 'prompt' in row ? row.output_mode : 'md',
    model: engine?.config_preview.model || '',
    url: engine?.config_preview.base_url || '',
    key: '',
  }
  modal.value = true
}
async function load() {
  const [available, summaries] = await Promise.all([
    api.get('/admin/engines'),
    api.get('/admin/summary-templates'),
  ])
  engines.value = available.data
  templates.value = summaries.data
}
async function run(fn: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await fn()
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
onMounted(() => run(load))
function save() {
  void run(async () => {
    const { id, name, provider, model, url, key, prompt } = form.value
    const config: Record<string, string> = {}
    if (!provider.startsWith('mock') && provider !== 'funasr')
      config.model = model
    if (remote.value) config.base_url = url
    if (provider === 'openai_compat' && key) config.api_key = key
    const kind = ['mock_asr', 'faster_whisper', 'funasr'].includes(provider)
      ? 'asr'
      : 'llm'
    const body = isEngine.value
      ? { name, config, ...(id ? {} : { kind, provider }) }
      : { name, prompt, output_mode: form.value.output_mode }
    if (id) await api.patch(path() + '/' + id, body)
    else await api.post(path(), body)
    form.value.key = ''
    modal.value = false
    result.value = {}
    await load()
  })
}
function change(id: string, patch?: Partial<Engine>) {
  const route = path() + '/' + id
  void run(async () => {
    if (patch) await api.patch(route, patch)
    else await api.delete(route)
    await load()
  })
}
function test(id: string) {
  void run(async () => {
    const { data } = await api.post('/admin/engines/' + id + '/test')
    result.value[id] = data.ok
      ? '连接成功 · ' + data.latency_ms + ' ms'
      : '连接失败'
  })
}
</script>
<template>
  <main>
    <WorkbenchHeader />
    <div class="heading">
      <h1>管理后台</h1>
      <NButton
        v-if="isEngine || tab === 'summary-templates'"
        type="primary"
        :disabled="busy"
        @click="edit()"
        ><template #icon><Plus :size="17" /></template
        >{{ isEngine ? '新增引擎' : '新增模板' }}</NButton
      >
    </div>
    <p v-if="error && !modal" role="alert" class="error">{{ error }}</p>
    <NTabs v-model:value="tab" type="line">
      <NTabPane name="engines" tab="引擎配置">
        <p v-if="!engines.length" class="muted">
          {{ busy ? '正在加载…' : '暂无引擎' }}
        </p>
        <section v-for="e in engines" :key="e.id">
          <span class="engine-icon"
            ><AudioLines v-if="e.kind === 'asr'" :size="21" /><NotebookText
              v-else
              :size="21"
          /></span>
          <div class="details">
            <strong>{{ e.name }}</strong>
            <NTag v-if="e.is_default" size="small" type="success">默认</NTag>
            <NTag v-if="!e.enabled" size="small">已停用</NTag>
            <p>
              {{ e.kind === 'asr' ? '语音识别' : '摘要' }} ·
              {{ providers.find((p) => p[0] === e.provider)?.[1] }}
              {{ e.config_preview.model }}
            </p>
            <span v-if="result[e.id]" role="status">{{ result[e.id] }}</span>
          </div>
          <div class="actions">
            <NButton size="small" :disabled="busy" @click="test(e.id)"
              ><template #icon><Activity :size="15" /></template>测试</NButton
            >
            <NButton
              v-if="!e.is_default && e.enabled && e.provider !== 'funasr'"
              size="small"
              :disabled="busy"
              @click="change(e.id, { is_default: true })"
              ><template #icon><Star :size="15" /></template>设为默认</NButton
            >
            <NButton
              v-if="!e.is_default"
              size="small"
              :title="e.enabled ? '停用' : '启用'"
              :aria-label="e.enabled ? '停用' : '启用'"
              :disabled="busy"
              @click="change(e.id, { enabled: !e.enabled })"
              ><Power :size="15"
            /></NButton>
            <NButton
              title="编辑"
              aria-label="编辑"
              size="small"
              :disabled="busy"
              @click="edit(e)"
              ><Pencil :size="15"
            /></NButton>
            <NPopconfirm
              v-if="!e.is_default"
              positive-text="确认删除"
              negative-text="取消"
              @positive-click="change(e.id)"
              ><template #trigger
                ><NButton
                  title="删除"
                  aria-label="删除"
                  size="small"
                  :disabled="busy"
                  ><Trash2 :size="15" /></NButton></template
              >删除引擎 {{ e.name }}？</NPopconfirm
            >
          </div>
        </section>
      </NTabPane>
      <NTabPane name="summary-templates" tab="摘要模板">
        <section v-for="t in templates" :key="t.id">
          <div class="details">
            <strong>{{ t.name }}</strong><NTag v-if="t.is_builtin" size="small"
              >内置</NTag
            >
            <NTag v-if="t.output_mode === 'structured'" size="small"
              >结构化</NTag
            >
            <p>{{ t.prompt }}</p>
          </div>
          <div class="actions">
            <NButton
              title="编辑"
              aria-label="编辑"
              size="small"
              :disabled="busy"
              @click="edit(t)"
              ><Pencil :size="15"
            /></NButton>
            <NPopconfirm
              v-if="!t.is_builtin"
              positive-text="确认删除"
              negative-text="取消"
              @positive-click="change(t.id)"
              ><template #trigger
                ><NButton
                  title="删除"
                  aria-label="删除"
                  size="small"
                  :disabled="busy"
                  ><Trash2 :size="15" /></NButton></template
              >删除模板 {{ t.name }}？</NPopconfirm
            >
          </div>
        </section>
      </NTabPane>
      <NTabPane name="users" tab="用户管理"><AdminUsers /></NTabPane>
      <NTabPane name="usage" tab="用量统计"
        ><AdminReport key="usage" kind="usage"
      /></NTabPane>
      <NTabPane name="audit" tab="审计日志"
        ><AdminReport key="audit" kind="audit"
      /></NTabPane>
      <NTabPane name="storage" tab="存储用量"
        ><AdminReport key="storage" kind="storage"
      /></NTabPane>
      <NTabPane name="settings" tab="系统设置"
        ><AdminSettings /><NetworkAudioSource
      /></NTabPane>
    </NTabs>
    <NModal
      v-model:show="modal"
      preset="card"
      :title="(form.id ? '编辑' : '新增') + (isEngine ? '引擎' : '模板')"
      :style="{ width: 'min(460px,95%)' }"
      @after-leave="form.key = ''"
    >
      <form @submit.prevent="save">
        <label
          >名称<input v-model.trim="form.name" maxlength="64" required
        /></label>
        <template v-if="isEngine">
          <label
            >类型<select v-model="form.provider" :disabled="!!form.id">
              <option
                v-for="[value, label] in providers"
                :key="value"
                :value="value"
              >
                {{ label }}
              </option>
            </select></label
          >
          <label
            v-if="
              !form.provider.startsWith('mock') && form.provider !== 'funasr'
            "
            >模型<input v-model.trim="form.model" required
          /></label>
          <label v-if="remote"
            >服务地址<input v-model.trim="form.url" type="url" required
          /></label>
          <label v-if="form.provider === 'openai_compat'"
            >API 密钥<input
              v-model="form.key"
              autocomplete="new-password"
              type="password"
              :placeholder="form.id ? '留空保留原密钥' : ''"
              :required="!form.id"
          /></label>
        </template>
        <label v-else
          >提示词<textarea
            v-model="form.prompt"
            rows="8"
            maxlength="64000"
            required
            placeholder="标题 {{title}} 语言 {{language}} 正文 {{transcript}}"
          />
        </label>
        <label v-if="!isEngine"
          >输出格式<select v-model="form.output_mode">
            <option value="md">Markdown</option>
            <option value="structured">结构化摘要</option>
          </select></label
        >
        <p v-if="error" class="error" role="alert">{{ error }}</p>
        <NButton type="primary" attr-type="submit" :loading="busy"
          ><template #icon><Save :size="16" /></template>保存</NButton
        >
      </form></NModal
    >
  </main>
</template>
<style scoped>
.heading {
  margin-bottom: 17px;
}
.heading h1 {
  margin: 0;
}
.engine-icon {
  display: grid;
  place-items: center;
  width: 42px;
  height: 42px;
  border-radius: 7px;
  background: #dff2f1;
  color: #096976;
}
.details strong {
  font-size: 16px;
}
.details p {
  font-size: 14px;
}
:deep(.n-tabs-tab) {
  padding: 16px 0;
  font-weight: 500;
}
@media (max-width: 540px) {
  .engine-icon {
    display: none;
  }
}
.heading,
section,
.actions {
  display: flex;
  align-items: center;
  gap: 12px;
  justify-content: space-between;
  flex-wrap: wrap;
}
section {
  padding: 20px;
  background: #fff;
  border-bottom: 1px solid #e4ebee;
}
.details {
  flex: 1 1 310px;
  min-width: 0;
  overflow-wrap: anywhere;
}
strong {
  margin-right: 10px;
}
p {
  margin: 5px 0;
  color: #566d7d;
  white-space: pre-wrap;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
form,
label {
  display: grid;
  gap: 8px;
}
form {
  gap: 16px;
}
input,
select,
textarea {
  font: inherit;
  color: inherit;
  min-width: 0;
  padding: 8px 12px;
  border: 1px solid #ccd9de;
  border-radius: 5px;
  background: white;
}
.actions {
  gap: 8px;
}
</style>
