import { defineStore } from 'pinia'
import { ref, watch } from 'vue'
import { useAuthStore } from './auth'
import type { AxiosInstance } from 'axios'
import type { Detail, Page, Segment, Transcript } from '../api/transcripts'

function defaultLibrary() {
  return {
    q: '',
    folderId: '',
    tag: '',
    recursive: true,
    sort: 'created_at',
    anchor: '',
  }
}

export const useTranscriptsStore = defineStore('transcripts', () => {
  const auth = useAuthStore()
  const library = ref(defaultLibrary())
  const items = ref<Transcript[]>([]),
    listQuery = ref(''),
    total = ref(0),
    page = ref(1)
  const detail = ref<Detail | null>(null),
    firstPage = ref(1),
    nextStart = ref<number | null>(null),
    segments = ref<Segment[]>([]),
    segmentTotal = ref(0)
  let generation = 0
  let listRequest = 0,
    detailRequest = 0
  function clear() {
    Object.assign(library.value, defaultLibrary())
    listQuery.value = ''
    page.value = 1
    clearContent()
  }
  watch(() => auth.session?.user.id, clear, { flush: 'sync' })
  function clearContent() {
    generation++
    items.value = []
    total.value = 0
    detail.value = null
    segments.value = []
    segmentTotal.value = 0
    firstPage.value = 1
    nextStart.value = null
  }
  async function loadList(
    api: AxiosInstance,
    requestedPage = 1,
    q = '',
    filters: {
      folder_id?: string
      tag?: string
      sort?: string
      recursive?: boolean
    } = {},
    signal?: AbortSignal,
  ) {
    const current = generation,
      request = ++listRequest
    const query = (page: number) =>
      api.get<Page<Transcript>>('/transcripts', {
        signal,
        params: { page, page_size: 20, q, ...filters },
      })
    let { data } = await query(requestedPage)
    if (current !== generation || request !== listRequest) return
    const lastPage = Math.max(1, Math.ceil(data.total / 20))
    if (requestedPage > lastPage) data = (await query(lastPage)).data
    if (current !== generation || request !== listRequest) return
    items.value = data.items
    listQuery.value = q
    total.value = data.total
    page.value = data.page
  }
  async function loadDetail(api: AxiosInstance, id: string) {
    const current = generation,
      request = ++detailRequest
    const { data } = await api.get<Detail>(`/transcripts/${id}`)
    if (current !== generation || request !== detailRequest) return null
    detail.value = data
    return data
  }
  function coversTime(ms: number) {
    return (
      (firstPage.value === 1 ||
        ms >= (segments.value[0]?.start_ms ?? Infinity)) &&
      (nextStart.value == null || ms < nextStart.value)
    )
  }
  async function loadSegments(
    api: AxiosInstance,
    id: string,
    append: boolean | 'previous' = false,
    aroundSeq?: number,
    aroundMs?: number,
  ) {
    const current = generation
    const next =
      append === 'previous'
        ? firstPage.value - 1
        : append
          ? Math.ceil(segments.value.length / 100) + firstPage.value
          : 1
    const { data } = await api.get<
      Page<Segment> & { next_start_ms: number | null }
    >(`/transcripts/${id}/segments`, {
      params: {
        page: next,
        page_size: 100,
        around_seq: aroundSeq,
        around_ms: aroundMs,
      },
    })
    if (current !== generation || detail.value?.id !== id) return
    if (append !== true) firstPage.value = data.page
    if (append !== 'previous') nextStart.value = data.next_start_ms
    segments.value =
      append === 'previous'
        ? [...data.items, ...segments.value]
        : append
          ? [...segments.value, ...data.items]
          : data.items
    segmentTotal.value = data.total
  }
  return {
    library,
    clearContent,
    listQuery,
    items,
    total,
    page,
    detail,
    segments,
    segmentTotal,
    firstPage,
    coversTime,
    clear,
    loadList,
    loadDetail,
    loadSegments,
  }
})
