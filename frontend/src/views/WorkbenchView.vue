<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  toRefs,
} from 'vue'
import { useRouter } from 'vue-router'
import {
  Mic,
  Upload,
  FolderInput,
  ListRestart,
  Search,
  AudioLines,
  FileAudio,
  ArrowDownWideNarrow,
  Clock3,
  Text,
} from '@lucide/vue'
import FolderBrowser from '../components/FolderBrowser.vue'
import TagBrowser from '../components/TagBrowser.vue'
import { useAuthStore } from '../stores/auth'
import {
  NButton,
  NCard,
  NCheckbox,
  NEmpty,
  NInput,
  NModal,
  NForm,
  NFormItem,
  NSelect,
  NProgress,
  NPagination,
} from 'naive-ui'
import WorkbenchHeader from '../components/WorkbenchHeader.vue'
import { useApi } from '../api'
import { errorMessage } from '../api/errors'
import { uploadTranscript, type UploadProgress } from '../api/transcripts'
import { useTranscriptsStore } from '../stores/transcripts'
import { formatTime } from '../lib/player'
const api = useApi(),
  records = useTranscriptsStore(),
  router = useRouter()
const { folderId, tag, sort, recursive } = toRefs(records.library)
const q = ref(records.library.q),
  error = ref(''),
  loading = ref(false),
  showUpload = ref(false),
  file = ref<File | null>(null),
  title = ref(''),
  language = ref('zh'),
  diarize = ref(false),
  uploading = ref(false),
  uploadError = ref('')
const progress = ref<UploadProgress>({ stage: 'hashing', percent: 0 })
const limits = ref<{
  used_bytes: number
  reserved_bytes: number
  quota_bytes: number
  max_file_bytes: number
}>()
const remaining = computed(() =>
  limits.value
    ? Math.max(
        0,
        limits.value.quota_bytes -
          limits.value.used_bytes -
          limits.value.reserved_bytes,
      )
    : 0,
)
function size(bytes: number) {
  if (bytes < 1024) return bytes + ' B'
  const unit = Math.min(3, Math.floor(Math.log2(bytes) / 10))
  return (
    (bytes / 1024 ** unit).toFixed(2) + ' ' + ['B', 'KiB', 'MiB', 'GiB'][unit]
  )
}
const limitError = computed(() => {
  if (!limits.value || !file.value) return ''
  if (file.value.size > limits.value.max_file_bytes)
    return '文件超过单个文件上限。'
  return file.value.size > remaining.value
    ? '剩余空间不足，无法上传该文件。'
    : ''
})
let quotaRequest = 0
async function loadLimits() {
  const request = ++quotaRequest
  try {
    const { data } = await api.get('/uploads/limits')
    if (request === quotaRequest && active) limits.value = data
  } catch {
    if (request === quotaRequest) limits.value = undefined
  }
}
function openUpload() {
  showUpload.value = true
  limits.value = undefined
  void loadLimits()
}
const auth = useAuthStore(),
  folders = ref<InstanceType<typeof FolderBrowser>>()
function filterFolder(id: string) {
  const changed = folderId.value !== id
  folderId.value = id
  void load(changed ? 1 : records.page)
}
function filterTag(id: string) {
  const changed = tag.value !== id
  tag.value = id
  void load(changed ? 1 : records.page)
}
function search() {
  records.library.q = q.value.trim()
  void load(1)
}
function resetFilters() {
  q.value = folderId.value = tag.value = ''
  sort.value = 'created_at'
  recursive.value = true
  search()
}
function clearSearch() {
  q.value = ''
  search()
}
function changeScope(value: boolean) {
  recursive.value = value
  void load(1)
}
const stageLabels = {
  hashing: '正在校验文件',
  uploading: '正在上传',
  checking: '正在验证音频',
  creating: '正在创建转写',
}
const statuses = {
  queued: '排队中',
  processing: '转写中',
  done: '已完成',
  failed: '未成功',
}
let timer: ReturnType<typeof setTimeout> | undefined,
  request = 0,
  active = true,
  controller: AbortController | undefined
let listRequest: AbortController | undefined
async function load(page = records.page, background = false) {
  const id = ++request
  listRequest?.abort()
  listRequest = new AbortController()
  loading.value = !background
  error.value = ''
  try {
    await records.loadList(
      api,
      page,
      records.library.q,
      {
        folder_id: folderId.value || undefined,
        recursive: folderId.value ? recursive.value : undefined,
        tag: tag.value || undefined,
        sort: sort.value,
      },
      listRequest.signal,
    )
    if (!active || request !== id) return
    const anchor = records.library.anchor
    if (anchor) {
      records.library.anchor = ''
      await nextTick()
      document
        .getElementById('record-' + anchor)
        ?.scrollIntoView({ block: 'center' })
    }
  } catch (cause) {
    if (active && request === id) error.value = errorMessage(cause)
  } finally {
    if (request === id) {
      loading.value = false
      listRequest = undefined
    }
  }
}
function poll() {
  clearTimeout(timer)
  if (!active || document.hidden) return
  if (!listRequest) void load(records.page, true)
  timer = setTimeout(poll, 5000)
}
onMounted(() => {
  records.clearContent()
  void load()
  document.addEventListener('visibilitychange', poll)
  poll()
})
onBeforeUnmount(() => {
  active = false
  clearTimeout(timer)
  document.removeEventListener('visibilitychange', poll)
  listRequest?.abort()
  controller?.abort()
  records.clearContent()
})
function choose(event: Event) {
  const selected = (event.target as HTMLInputElement).files?.[0] || null
  file.value = selected
  title.value = selected?.name || ''
  uploadError.value = ''
}
function closeUpload() {
  if (!uploading.value) {
    showUpload.value = false
    file.value = null
    uploadError.value = ''
  }
}
async function upload() {
  if (!file.value || uploading.value || limitError.value) return
  if (file.value.size === 0) {
    uploadError.value = '请选择非空音频文件。'
    return
  }
  uploading.value = true
  uploadError.value = ''
  controller = new AbortController()
  try {
    const result = await uploadTranscript(
      api,
      file.value,
      {
        title: title.value,
        language: language.value,
        diarize: diarize.value,
        folder_id: folderId.value,
      },
      (value) => {
        progress.value = value
      },
      controller.signal,
    )
    showUpload.value = false
    await router.push(`/transcripts/${result.transcript_id}`)
  } catch (cause) {
    if (active) {
      uploadError.value = controller.signal.aborted
        ? '已取消上传。'
        : errorMessage(cause)
      void loadLimits()
    }
  } finally {
    uploading.value = false
  }
}
</script>
<template>
  <main class="workbench">
    <WorkbenchHeader />
    <section class="page-heading">
      <div>
        <h1>我的转写</h1>
      </div>
      <div class="actions workbench-actions">
        <NButton type="primary" @click="router.push('/live/new')"
          ><template #icon><Mic :size="17" /></template>实时转写</NButton
        >
        <NButton @click="openUpload"
          ><template #icon><Upload :size="17" /></template>上传文件</NButton
        >
      </div>
    </section>
    <div class="library">
      <aside>
        <FolderBrowser
          ref="folders"
          :selected="folderId"
          @filter="filterFolder"
        />
        <NCheckbox
          v-if="folderId"
          :checked="recursive"
          @update:checked="changeScope"
          >包含子文件夹</NCheckbox
        >
        <TagBrowser :selected="tag" @filter="filterTag" />
      </aside>
      <section class="results">
        <form class="search-bar" @submit.prevent="search">
          <NInput
            v-model:value="q"
            placeholder="搜索标题或转写内容"
            :input-props="{ 'aria-label': '搜索转写' }"
            clearable
            :maxlength="255"
            @clear="clearSearch"
            ><template #prefix
              ><Search :size="17" color="#6d828f" /></template></NInput
          ><NButton
            attr-type="submit"
            secondary
            type="primary"
            :loading="loading"
            >搜索</NButton
          >
          <div class="sorter">
            <ArrowDownWideNarrow :size="16" />
            <select v-model="sort" aria-label="排序方式" @change="load(1)">
              <option value="created_at">创建时间</option>
              <option value="updated_at">最近更新</option>
              <option value="duration">时长优先</option>
            </select>
          </div>
        </form>
        <div
          v-if="records.library.q || folderId || tag || sort !== 'created_at'"
          class="filter-summary"
        >
          <span class="muted">共 {{ records.total }} 条</span>
          <NButton size="small" quaternary @click="resetFilters"
            ><template #icon><ListRestart /></template>重置筛选</NButton
          >
        </div>
        <p v-if="error" class="error" role="alert">
          {{ error }} <NButton size="small" @click="load()">重试</NButton>
        </p>
        <NEmpty
          v-if="!records.items.length && !loading && !error"
          :description="
            records.library.q || folderId || tag
              ? '没有匹配的转写'
              : '暂无转写记录，上传第一个文件吧'
          "
        />
        <ul v-else class="transcript-list">
          <li
            v-for="item in records.items"
            :id="'record-' + item.id"
            :key="item.id"
          >
            <RouterLink
              :to="
                item.active_session_id
                  ? '/live/' + item.active_session_id
                  : {
                      path: '/transcripts/' + item.id,
                      query: item.match_seq ? { seq: item.match_seq } : {},
                    }
              "
              @click.exact="records.library.anchor = item.id"
              ><span
                class="source-icon"
                :class="item.source_type"
                :title="item.source_type === 'live' ? '实时转写' : '文件转写'"
                ><AudioLines
                  v-if="item.source_type === 'live'"
                  :size="22" /><FileAudio v-else :size="21"
              /></span>
              <div class="record-info">
                <strong>{{ item.title }}</strong>
                <span v-if="item.match_seq" class="match"
                  >第 {{ item.match_seq }} 段</span
                >
                <div v-if="item.tags.length" class="labels">
                  <span v-for="t in item.tags" :key="t.id"
                    ><i :style="{ background: t.color }" />{{ t.name }}</span
                  >
                </div>
                <p class="metadata">
                  <span>{{
                    new Date(item.created_at).toLocaleString('zh-CN', {
                      year: 'numeric',
                      month: '2-digit',
                      day: '2-digit',
                      hour: '2-digit',
                      minute: '2-digit',
                      hour12: false,
                    })
                  }}</span>
                  <span
                    ><Clock3 :size="13" />{{
                      formatTime(item.duration_ms)
                    }}</span
                  >
                  <span><Text :size="13" />{{ item.char_count }} 字</span>
                </p>
              </div>
              <span class="status" :class="item.status">{{
                item.active_session_id ? '返回主持台' : statuses[item.status]
              }}</span></RouterLink
            >
            <NButton
              v-if="
                item.owner_id === auth.session?.user.id &&
                !['queued', 'processing'].includes(item.status)
              "
              title="移动转写"
              aria-label="移动转写"
              quaternary
              circle
              @click="folders?.move(item)"
              ><FolderInput :size="18"
            /></NButton>
            <span v-else class="move-space" />
          </li>
        </ul>
        <NPagination
          v-if="records.total > 20"
          :page="records.page"
          :item-count="records.total"
          :page-size="20"
          :page-slot="5"
          @update:page="load"
        />
      </section>
    </div>
    <NModal
      :show="showUpload"
      :mask-closable="!uploading"
      :close-on-esc="!uploading"
      @update:show="closeUpload"
      ><NCard
        title="上传并转写"
        class="upload-dialog"
        role="dialog"
        aria-modal="true"
        aria-label="上传并转写"
      >
        <NForm @submit.prevent="upload">
          <NFormItem label="音频或视频文件"
            ><input
              aria-label="音频或视频文件"
              type="file"
              accept=".mp3,.wav,.m4a,.aac,.flac,.ogg,.mp4,.mov,.mkv,.avi"
              :disabled="uploading"
              @change="choose"
          /></NFormItem>
          <div v-if="limits" class="muted">
            可用 {{ size(remaining) }} / {{ size(limits.quota_bytes) }} ·
            单文件上限 {{ size(limits.max_file_bytes) }}
            <span v-if="limits.reserved_bytes">
              · 预留 {{ size(limits.reserved_bytes) }}</span
            >
            <span v-if="file"> · 已选 {{ size(file.size) }}</span>
            <NButton v-if="limitError" size="small" @click="loadLimits"
              >刷新配额</NButton
            >
          </div>
          <NFormItem label="标题"
            ><NInput
              v-model:value="title"
              :disabled="uploading"
              :maxlength="255"
              :input-props="{ 'aria-label': '标题' }"
          /></NFormItem>
          <NFormItem label="识别语言"
            ><NSelect
              v-model:value="language"
              :disabled="uploading"
              :options="[
                { label: '中文', value: 'zh' },
                { label: '英语', value: 'en' },
              ]"
          /></NFormItem>
          <NFormItem :show-label="false">
            <NCheckbox v-model:checked="diarize" :disabled="uploading"
              >区分说话人</NCheckbox
            >
          </NFormItem>
          <div v-if="uploading" role="status">
            <p>{{ stageLabels[progress.stage] }} {{ progress.percent }}%</p>
            <NProgress
              type="line"
              :percentage="progress.percent"
              :processing="true"
            />
          </div>
          <p v-if="limitError || uploadError" class="error" role="alert">
            {{ limitError || uploadError }}
          </p>
          <div class="actions">
            <NButton
              v-if="
                uploading && ['hashing', 'uploading'].includes(progress.stage)
              "
              @click="controller?.abort()"
              >取消上传</NButton
            >
            <NButton v-else :disabled="uploading" @click="closeUpload"
              >关闭</NButton
            ><NButton
              type="primary"
              attr-type="submit"
              :loading="uploading"
              :disabled="!file || !title.trim() || !!limitError"
              >开始转写</NButton
            >
          </div>
        </NForm>
      </NCard></NModal
    >
  </main>
</template>
<style scoped>
.match {
  margin-left: 8px;
  font-size: 13px;
  color: #117b65;
  white-space: nowrap;
}
.library {
  display: grid;
  grid-template-columns: 220px minmax(0, 1fr);
  gap: 32px;
  align-items: start;
}
aside {
  min-width: 0;
  padding-right: 12px;
}
.transcript-list li {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 12px 0 16px;
}
.workbench .page-heading {
  margin: 36px 0 30px;
}
.page-heading h1 {
  margin: 0;
}
.workbench-actions .n-button {
  height: 40px;
  padding: 0 18px;
}
.transcript-list {
  border: 1px solid #e0e7ec;
  border-radius: 8px;
  background: white;
  margin-bottom: 18px;
  overflow: hidden;
}
.transcript-list li:hover {
  background: #f7fcfc;
}
.transcript-list a:hover {
  text-decoration: none;
  color: #095d68;
}
.transcript-list strong {
  font-size: 16px;
  font-weight: 600;
}
.record-info {
  flex: 1;
}
.source-icon {
  display: grid;
  place-items: center;
  flex: none;
  width: 42px;
  height: 42px;
  background: #edf1fc;
  color: #5067ae;
  border-radius: 8px;
}
.source-icon.live {
  background: #dff3f0;
  color: #087481;
}
.metadata,
.metadata span,
.status,
.sorter {
  display: flex;
  align-items: center;
  gap: 5px;
}
.metadata {
  flex-wrap: wrap;
  gap: 4px 16px;
  color: #647987;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}
.status {
  color: #956014;
  background: #fff5dd;
  border-radius: 5px;
  padding: 4px 9px;
  font-size: 13px;
  flex: none;
}
.status.done {
  background: #e4f6ee;
  color: #13714c;
}
.status.failed {
  background: #fff0ef;
  color: #b73647;
}
.status.processing {
  background: #eaf1ff;
  color: #355fba;
}
.status:before {
  content: '';
  width: 6px;
  height: 6px;
  background: currentColor;
  border-radius: 50%;
}
.move-space {
  width: 38px;
}
.sorter {
  background: white;
  border: 1px solid #d9e2e7;
  border-radius: 7px;
  padding: 0 10px;
  color: #536573;
}
.results :deep(.n-empty) {
  padding: 78px 0;
}
.transcript-list a {
  flex: 1;
  min-width: 0;
}
.transcript-list a div {
  min-width: 0;
}
.results {
  min-width: 0;
}
.filter-summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}
.search-bar {
  max-width: none;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  gap: 8px;
}
select {
  padding: 7px 0;
  border: 0;
  border-radius: 5px;
  color: #35485a;
  background: white;
  font: inherit;
}
.sorter {
  justify-self: end;
}
.labels,
.labels span {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 13px;
  overflow-wrap: anywhere;
}
.labels {
  margin-top: 6px;
  gap: 12px;
}
.labels i {
  width: 9px;
  height: 9px;
  border-radius: 50%;
}
@media (max-width: 1050px) {
  .search-bar {
    grid-template-columns: minmax(0, 1fr) auto auto;
  }
}
@media (max-width: 530px) {
  .search-bar {
    grid-template-columns: minmax(0, 1fr) auto;
  }
  .sorter {
    grid-column: 1/-1;
    justify-self: end;
  }
  .workbench .page-heading {
    margin: 22px 0;
    gap: 15px;
  }
  .workbench-actions {
    width: 100%;
  }
  .workbench-actions .n-button {
    flex: 1;
  }
  .source-icon,
  .metadata span:nth-child(3) {
    display: none;
  }
  .transcript-list li {
    padding: 0 6px 0 12px;
    gap: 0;
  }
  .transcript-list a {
    gap: 6px;
    align-items: flex-start;
    flex-direction: column;
  }
  .metadata {
    font-size: 12px;
    gap: 8px;
  }
  .status {
    font-size: 12px;
    padding: 2px 6px;
  }
  .move-space {
    display: none;
  }
}
@media (max-width: 720px) {
  .library {
    grid-template-columns: 100%;
    gap: 16px;
  }
  aside {
    padding: 0 0 12px;
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px 16px;
    border: 0;
    border-bottom: 1px solid #dbe3e7;
  }
  aside :deep(.bar) {
    margin-top: 0;
  }
  aside > .n-checkbox {
    grid-column: 1;
    grid-row: 2;
  }
}
</style>
