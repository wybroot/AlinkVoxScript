<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { NButton, NModal, NPopconfirm } from 'naive-ui'
import { Plus, Pencil, Trash2, Tags } from '@lucide/vue'
import type { Tag, Detail } from '../api/transcripts'
import { useApi } from '../api'
import { errorMessage } from '../api/errors'
const props = defineProps<{ selected?: string; detail?: Detail }>()
const emit = defineEmits<{ filter: [id: string]; assigned: [tags: Tag[]] }>()
const api = useApi(),
  tags = ref<Tag[]>([]),
  error = ref(''),
  busy = ref(false)
const name = ref(''),
  color = ref('#087b69'),
  editing = ref(''),
  open = ref(false),
  picking = ref(false),
  ids = ref<string[]>([])
async function reload() {
  tags.value = (await api.get('/tags')).data
}
onMounted(async () => {
  try {
    await reload()
    if (props.selected && !tags.value.some((t) => t.id === props.selected))
      emit('filter', '')
  } catch (e) {
    error.value = errorMessage(e)
  }
})
function edit(tag?: Tag) {
  editing.value = tag?.id || ''
  name.value = tag?.name || ''
  color.value = tag?.color || '#087b69'
  error.value = ''
  open.value = true
}
async function manage(remove = false) {
  busy.value = true
  error.value = ''
  try {
    const body = { name: name.value.trim(), color: color.value }
    if (remove) await api.delete('/tags/' + editing.value)
    else if (editing.value) await api.patch('/tags/' + editing.value, body)
    else {
      const { data } = await api.post<Tag>('/tags', body)
      if (props.detail) ids.value.push(data.id)
    }
    await reload()
    open.value = false
    if (!props.detail)
      emit(
        'filter',
        remove && props.selected === editing.value ? '' : props.selected || '',
      )
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
function show() {
  ids.value = props.detail?.tags.map((t) => t.id) || []
  picking.value = true
  error.value = ''
}
async function assign() {
  busy.value = true
  error.value = ''
  try {
    await api.put('/transcripts/' + props.detail!.id + '/tags', {
      tag_ids: ids.value,
    })
    emit(
      'assigned',
      tags.value.filter((t) => ids.value.includes(t.id)),
    )
    picking.value = false
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <template v-if="detail">
    <NButton size="small" @click="show"
      ><template #icon><Tags :size="16" /></template>设置标签</NButton
    >
    <span v-for="t in detail.tags" :key="t.id" class="label"
      ><i :style="{ background: t.color }" />{{ t.name }}</span
    >
    <NModal
      v-model:show="picking"
      preset="card"
      title="我的标签"
      :style="{ width: 'min(400px,95%)' }"
    >
      <label v-for="t in tags" :key="t.id" class="pick"
        ><input v-model="ids" :value="t.id" type="checkbox" /><i
          :style="{ background: t.color }"
        />{{ t.name }}</label
      >
      <p v-if="error && !open" class="error" role="alert">{{ error }}</p>
      <div class="bar">
        <NButton @click="edit()">新建标签</NButton
        ><NButton type="primary" :loading="busy" @click="assign"
          >应用标签</NButton
        >
      </div>
    </NModal>
  </template>
  <section v-else>
    <div class="bar">
      <strong>标签</strong
      ><NButton
        aria-label="新建标签"
        title="新建标签"
        circle
        quaternary
        size="small"
        @click="edit()"
        ><Plus :size="17"
      /></NButton>
    </div>
    <div
      v-for="t in tags"
      :key="t.id"
      class="tag"
      :class="{ active: selected === t.id }"
    >
      <button
        class="label"
        :aria-pressed="selected === t.id"
        @click="emit('filter', selected === t.id ? '' : t.id)"
      >
        <i :style="{ background: t.color }" />{{ t.name }}
      </button>
      <NButton
        title="编辑标签"
        :aria-label="'编辑标签 ' + t.name"
        quaternary
        circle
        size="small"
        @click="edit(t)"
        ><Pencil :size="14"
      /></NButton>
    </div>
    <p v-if="error && !open" class="error" role="alert">{{ error }}</p>
  </section>
  <NModal
    v-model:show="open"
    preset="card"
    :title="editing ? '编辑标签' : '新建标签'"
    :style="{ width: 'min(400px,95%)' }"
  >
    <form @submit.prevent="manage()">
      <div class="bar">
        <input v-model="color" type="color" aria-label="标签颜色" /><input
          v-model="name"
          aria-label="标签名称"
          placeholder="标签名称"
          required
          maxlength="32"
        />
      </div>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <div class="bar">
        <NPopconfirm
          v-if="editing"
          positive-text="删除"
          negative-text="取消"
          @positive-click="manage(true)"
          ><template #trigger
            ><NButton
              aria-label="删除标签"
              title="删除标签"
              circle
              quaternary
              type="error"
              ><Trash2 :size="16" /></NButton></template
          >确认从所有转写中删除此标签？</NPopconfirm
        ><NButton type="primary" attr-type="submit" :loading="busy"
          >保存标签</NButton
        >
      </div>
    </form>
  </NModal>
</template>
<style scoped>
section {
  margin-top: 20px;
  border-top: 1px solid #dae4e6;
}
.bar,
.label,
.tag,
.pick {
  display: flex;
  gap: 8px;
  align-items: center;
  overflow-wrap: anywhere;
}
.bar {
  justify-content: space-between;
  margin-top: 12px;
}
@media (max-width: 720px) {
  section {
    margin-top: 0;
    border-top: 0;
  }
}
.pick,
.tag {
  padding: 4px 0;
  border-radius: 5px;
  min-height: 32px;
}
.tag:hover,
.active {
  background: #dff3ec;
  color: #087660;
}
button.label {
  flex: 1;
  min-width: 0;
  text-align: left;
  background: transparent;
  border: 0;
  color: inherit;
  font: inherit;
  cursor: pointer;
  padding: 6px;
}
i {
  width: 10px;
  height: 10px;
  flex: none;
  border-radius: 50%;
}
input:not([type]) {
  padding: 9px;
  border: 1px solid #bdd0d5;
  flex: 1;
  min-width: 0;
  border-radius: 4px;
  font: inherit;
}
</style>
