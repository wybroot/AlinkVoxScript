import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import axios from 'axios'
import MockAdapter from 'axios-mock-adapter'
import { useTranscriptsStore } from './transcripts'
describe('转写状态及请求竞态', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })
  it('分页段落按序追加并复用可恢复的任务信息', async () => {
    const api = axios.create(),
      mock = new MockAdapter(api),
      store = useTranscriptsStore()
    mock
      .onGet('/transcripts')
      .reply(200, { items: [{ id: 't' }], total: 1, page: 1 })
    mock.onGet('/transcripts/t').reply(200, {
      id: 't',
      status: 'done',
      latest_job: { id: 'j', progress: 100 },
    })
    mock.onGet('/transcripts/t/segments').reply((config) => [
      200,
      {
        items: Array.from({ length: 100 }, (_, n) => ({
          id: `${config.params.page}-${n}`,
        })),
        total: 200,
      },
    ])
    await store.loadList(api)
    expect(store.items[0]?.id).toBe('t')
    await store.loadDetail(api, 't')
    await store.loadSegments(api, 't')
    await store.loadSegments(api, 't', true)
    expect(store.segments).toHaveLength(200)
    expect(store.segments[100]?.id).toBe('2-0')
  })
  it('退出/切换记录后旧响应不能重新填回私有内容', async () => {
    const api = axios.create(),
      mock = new MockAdapter(api),
      store = useTranscriptsStore()
    let respond!: (value: [number, object]) => void
    mock.onGet('/transcripts').reply(
      () =>
        new Promise((resolve) => {
          respond = resolve
        }),
    )
    const pending = store.loadList(api)
    await Promise.resolve()
    store.clear()
    respond([200, { items: [{ id: 'private' }], total: 1, page: 1 }])
    await pending
    expect(store.items).toEqual([])
    mock.onGet('/transcripts/t').reply(
      () =>
        new Promise((resolve) => {
          respond = resolve
        }),
    )
    const detail = store.loadDetail(api, 't')
    await Promise.resolve()
    store.clear()
    respond([200, { id: 'private' }])
    expect(await detail).toBeNull()
    expect(store.detail).toBeNull()
  })
})
