import { defineStore } from 'pinia'
import { ref } from 'vue'
import type { AxiosInstance } from 'axios'
import type { Detail, Page, Segment, Transcript } from '../api/transcripts'

export const useTranscriptsStore = defineStore('transcripts', () => {
  const items = ref<Transcript[]>([]),
    total = ref(0),
    page = ref(1)
  const detail = ref<Detail | null>(null),
    segments = ref<Segment[]>([]),
    segmentTotal = ref(0)
  let generation = 0
  let listRequest = 0,
    detailRequest = 0
  function clear() {
    generation++
    items.value = []
    total.value = 0
    page.value = 1
    detail.value = null
    segments.value = []
    segmentTotal.value = 0
  }
  async function loadList(
    api: AxiosInstance,
    requestedPage = 1,
    q = '',
    filters: { folder_id?: string; tag?: string; sort?: string } = {},
  ) {
    const current = generation,
      request = ++listRequest
    const { data } = await api.get<Page<Transcript>>('/transcripts', {
      params: { page: requestedPage, page_size: 20, q, ...filters },
    })
    if (current !== generation || request !== listRequest) return
    items.value = data.items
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
  async function loadSegments(api: AxiosInstance, id: string, append = false) {
    const current = generation
    const next = append ? Math.floor(segments.value.length / 100) + 1 : 1
    const { data } = await api.get<Page<Segment>>(
      `/transcripts/${id}/segments`,
      { params: { page: next, page_size: 100 } },
    )
    if (current !== generation || detail.value?.id !== id) return
    segments.value = append ? [...segments.value, ...data.items] : data.items
    segmentTotal.value = data.total
  }
  return {
    items,
    total,
    page,
    detail,
    segments,
    segmentTotal,
    clear,
    loadList,
    loadDetail,
    loadSegments,
  }
})
