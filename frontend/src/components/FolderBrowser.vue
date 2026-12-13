<script setup lang="ts">
import { computed, onMounted, ref, h } from 'vue'
import {
  Folder,
  FolderPlus,
  FolderInput,
  Library,
  Pencil,
  Trash2,
} from '@lucide/vue'
import { NButton, NModal, NTree } from 'naive-ui'
import type { Transcript } from '../api/transcripts'
import { useApi } from '../api'
import { errorMessage } from '../api/errors'
interface Node {
  id: string
  name: string
  children: Node[]
  [key: string]: unknown
}
const props = defineProps<{ selected: string }>()
const emit = defineEmits<{ filter: [id: string] }>()
const api = useApi(),
  tree = ref<Node[]>([]),
  error = ref(''),
  busy = ref(false)
const dialog = ref(false),
  name = ref(''),
  target = ref(''),
  item = ref<Transcript>(),
  action = ref<'create' | 'edit' | 'delete' | 'move'>('create')
const titles = {
  create: '新建文件夹',
  edit: '编辑文件夹',
  delete: '删除文件夹',
  move: '移动转写',
}
function flatten(
  nodes: Node[],
  prefix = '',
  parent = '',
  skip = '',
): { id: string; name: string; path: string; parent: string }[] {
  return nodes.flatMap((n) =>
    n.id === skip
      ? []
      : [
          { id: n.id, name: n.name, path: prefix + n.name, parent },
          ...flatten(n.children, prefix + n.name + ' / ', n.id, skip),
        ],
  )
}
const current = computed(() =>
  flatten(tree.value).find((n) => n.id === props.selected),
)
const options = computed(() =>
  flatten(tree.value, '', '', action.value === 'edit' ? props.selected : ''),
)
async function reload() {
  tree.value = (await api.get('/folders')).data
}
onMounted(async () => {
  try {
    await reload()
    if (props.selected && !current.value) emit('filter', '')
  } catch (e) {
    error.value = errorMessage(e)
  }
})
function show(mode: typeof action.value, record?: Transcript) {
  action.value = mode
  error.value = ''
  name.value = mode === 'create' ? '' : current.value?.name || ''
  target.value =
    mode === 'edit'
      ? current.value?.parent || ''
      : mode === 'move'
        ? record?.folder_id || ''
        : props.selected
  item.value = record
  dialog.value = true
}
defineExpose({ move: (record: Transcript) => show('move', record) })
async function submit() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const folder = '/folders/' + props.selected
    const body = { name: name.value.trim(), parent_id: target.value || null }
    let next = props.selected
    if (action.value === 'create')
      next = (await api.post('/folders', body)).data.id
    if (action.value === 'edit') await api.patch(folder, body)
    if (action.value === 'delete') {
      await api.delete(folder)
      next = current.value?.parent || ''
    }
    if (action.value === 'move') {
      await api.patch('/transcripts/' + item.value!.id, {
        folder_id: target.value || null,
      })
      dialog.value = false
      emit('filter', next)
      return
    }
    dialog.value = false
    await reload()
    emit('filter', next)
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <nav aria-label="文件夹">
    <div class="tools">
      <strong>文件夹</strong>
      <NButton
        quaternary
        circle
        size="small"
        title="新建文件夹"
        aria-label="新建文件夹"
        @click="show('create')"
        ><FolderPlus :size="17"
      /></NButton>
      <template v-if="current">
        <NButton
          quaternary
          circle
          size="small"
          title="编辑文件夹"
          aria-label="编辑文件夹"
          @click="show('edit')"
          ><Pencil :size="16"
        /></NButton>
        <NButton
          quaternary
          circle
          size="small"
          title="删除文件夹"
          aria-label="删除文件夹"
          @click="show('delete')"
          ><Trash2 :size="16"
        /></NButton>
      </template>
    </div>
    <button
      type="button"
      class="all"
      :class="{ chosen: !selected }"
      @click="emit('filter', '')"
    >
      <Library :size="17" />全部转写
    </button>
    <NTree
      v-if="tree.length"
      :key="JSON.stringify(tree)"
      block-line
      default-expand-all
      :data="tree"
      key-field="id"
      label-field="name"
      :selected-keys="[selected]"
      :render-prefix="() => h(Folder, { size: 16 })"
      @update:selected-keys="(keys) => emit('filter', String(keys[0] || ''))"
    />
    <p v-if="error && !dialog" class="error" role="alert">{{ error }}</p>
  </nav>
  <NModal
    v-model:show="dialog"
    preset="card"
    :title="titles[action]"
    :style="{ width: 'min(410px, 95%)' }"
    :closable="!busy"
    :mask-closable="!busy"
  >
    <form @submit.prevent="submit">
      <p v-if="action === 'move'" style="overflow-wrap: anywhere">
        {{ item?.title }}
      </p>
      <p v-if="action === 'delete'">确认删除「{{ name }}」？</p>
      <template v-else>
        <label v-if="action !== 'move'"
          >文件夹名称<input v-model="name" required maxlength="64" autofocus
        /></label>
        <label
          >{{ action === 'move' ? '目标文件夹' : '上级文件夹' }}
          <select v-model="target">
            <option value="">
              {{ action === 'move' ? '不放入文件夹' : '顶层' }}
            </option>
            <option v-for="o in options" :key="o.id" :value="o.id">
              {{ o.path }}
            </option>
          </select></label
        >
      </template>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <NButton
        attr-type="submit"
        :disabled="action === 'move' && target === (item?.folder_id || '')"
        :type="action === 'delete' ? 'error' : 'primary'"
        :loading="busy"
        ><template v-if="action === 'move'" #icon
          ><FolderInput :size="17" /></template
        >{{
          action === 'delete' ? '确认删除' : action === 'move' ? '移动' : '保存'
        }}</NButton
      >
    </form>
  </NModal>
</template>
<style scoped>
nav {
  min-width: 0;
  max-height: 48vh;
  overflow: auto;
}
.tools,
.all {
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 36px;
}
.tools strong {
  margin-right: auto;
}
.all {
  padding: 8px;
  width: 100%;
  border: 0;
  background: none;
  color: inherit;
  cursor: pointer;
  border-radius: 5px;
  font: inherit;
}
.chosen,
.all:hover {
  color: #087660;
  background: #dff3ec;
}
input,
select {
  width: 100%;
  box-sizing: border-box;
  display: block;
  font: inherit;
  border: 1px solid #bdd0d5;
  border-radius: 5px;
  padding: 9px;
  background: white;
  margin: 6px 0 18px;
}
</style>
