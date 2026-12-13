<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Mic, Upload, FolderInput } from '@lucide/vue'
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
  NTag,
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
const q = ref(''),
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
const auth = useAuthStore(),
  folders = ref<InstanceType<typeof FolderBrowser>>(),
  folderId = ref('')
function filterFolder(id: string) {
  folderId.value = id
  void load(1)
}
const tag = ref(''),
  sort = ref('created_at')
function filterTag(id: string) {
  tag.value = id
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
  active = true,
  controller: AbortController | undefined
async function load(page = records.page) {
  loading.value = true
  error.value = ''
  try {
    await records.loadList(api, page, q.value.trim(), {
      folder_id: folderId.value || undefined,
      tag: tag.value || undefined,
      sort: sort.value,
    })
  } catch (cause) {
    if (active) error.value = errorMessage(cause)
  } finally {
    loading.value = false
  }
}
async function poll() {
  await load()
  if (active)
    timer = setTimeout(() => {
      void poll()
    }, 5000)
}
onMounted(() => {
  records.clear()
  void poll()
})
onBeforeUnmount(() => {
  active = false
  clearTimeout(timer)
  controller?.abort()
  records.clear()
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
  if (!file.value || uploading.value) return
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
    if (active) uploadError.value = errorMessage(cause)
  } finally {
    uploading.value = false
  }
}
</script>
<template>
  <main>
    <WorkbenchHeader />
    <section class="page-heading">
      <div>
        <h1>我的转写</h1>
        <p class="muted">上传音频或视频，让每一次讨论都有迹可循。</p>
      </div>
      <div class="actions workbench-actions">
        <NButton @click="router.push('/live/new')"
          ><template #icon><Mic :size="17" /></template>实时转写</NButton
        >
        <NButton type="primary" @click="showUpload = true"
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
        /><TagBrowser :selected="tag" @filter="filterTag" />
      </aside>
      <section class="results">
        <form class="search-bar" @submit.prevent="load(1)">
          <NInput
            v-model:value="q"
            placeholder="搜索标题或转写内容"
            :input-props="{ 'aria-label': '搜索转写' }"
            clearable
            @clear="
              () => {
                q = ''
                load(1)
              }
            "
          /><NButton attr-type="submit" :loading="loading">搜索</NButton>
          <select v-model="sort" aria-label="排序方式" @change="load(1)">
            <option value="created_at">创建时间</option>
            <option value="updated_at">最近更新</option>
            <option value="duration">时长优先</option>
          </select>
        </form>
        <p v-if="error" class="error" role="alert">
          {{ error }} <NButton size="small" @click="load()">重试</NButton>
        </p>
        <NEmpty
          v-if="!records.items.length"
          :description="
            q || folderId || tag
              ? '没有匹配的转写'
              : '暂无转写记录，上传第一个文件吧'
          "
        />
        <ul v-else class="transcript-list">
          <li v-for="item in records.items" :key="item.id">
            <RouterLink
              :to="
                item.active_session_id
                  ? '/live/' + item.active_session_id
                  : '/transcripts/' + item.id
              "
              ><div>
                <strong>{{ item.title }}</strong>
                <div v-if="item.tags.length" class="labels">
                  <span v-for="t in item.tags" :key="t.id"
                    ><i :style="{ background: t.color }" />{{ t.name }}</span
                  >
                </div>
                <p class="muted">
                  {{ new Date(item.created_at).toLocaleString() }} ·
                  {{ formatTime(item.duration_ms) }} · {{ item.char_count }} 字
                </p>
              </div>
              <NTag
                :type="
                  item.status === 'done'
                    ? 'success'
                    : item.status === 'failed'
                      ? 'error'
                      : 'info'
                "
                >{{
                  item.active_session_id ? '返回主持台' : statuses[item.status]
                }}</NTag
              ></RouterLink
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
          </li>
        </ul>
        <NPagination
          v-if="records.total > 20"
          :page="records.page"
          :item-count="records.total"
          :page-size="20"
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
          <p v-if="uploadError" class="error" role="alert">{{ uploadError }}</p>
          <div class="actions">
            <NButton :disabled="uploading" @click="closeUpload">关闭</NButton
            ><NButton
              type="primary"
              attr-type="submit"
              :loading="uploading"
              :disabled="!file || !title.trim()"
              >开始转写</NButton
            >
          </div>
        </NForm>
      </NCard></NModal
    >
  </main>
</template>
<style scoped>
.library {
  display: grid;
  grid-template-columns: 225px minmax(0, 1fr);
  gap: 26px;
  align-items: start;
}
aside {
  min-width: 0;
  border-right: 1px solid #dbe3e7;
  padding-right: 16px;
}
.transcript-list li {
  display: flex;
  align-items: center;
  gap: 8px;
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
.search-bar {
  max-width: none;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  gap: 8px;
}
select {
  padding: 7px;
  border: 1px solid #ccd9de;
  border-radius: 5px;
  color: #35485a;
  background: white;
  font: inherit;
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
@media (max-width: 480px) {
  .search-bar {
    grid-template-columns: minmax(0, 1fr) auto;
  }
  .search-bar select {
    grid-column: 1/-1;
    justify-self: end;
  }
}
@media (max-width: 720px) {
  .library {
    grid-template-columns: 100%;
    gap: 16px;
  }
  aside {
    padding: 0 0 12px;
    border: 0;
    border-bottom: 1px solid #dbe3e7;
  }
}
</style>
