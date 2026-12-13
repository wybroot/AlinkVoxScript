import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import axios from 'axios'
import MockAdapter from 'axios-mock-adapter'
import { useTranscriptsStore } from './transcripts'
import { useAuthStore } from './auth'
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
        page: config.params.page,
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
  it('搜索直达第二页，前后加载保持连续', async () => {
    const api = axios.create(),
      mock = new MockAdapter(api),
      store = useTranscriptsStore()
    mock.onGet('/transcripts/t').reply(200, { id: 't' })
    mock.onGet('/transcripts/t/segments').reply(({ params }) => {
      const page = params.around_seq === 175 ? 2 : params.page
      return [
        200,
        {
          page,
          total: 300,
          items: Array.from({ length: 100 }, (_, i) => ({
            seq: (page - 1) * 100 + i + 1,
          })),
        },
      ]
    })
    await store.loadDetail(api, 't')
    await store.loadSegments(api, 't', false, 175)
    expect(store.firstPage).toBe(2)
    await store.loadSegments(api, 't', 'previous')
    await store.loadSegments(api, 't', true)
    expect(store.segments.map((row) => row.seq)).toEqual(
      Array.from({ length: 300 }, (_, i) => i + 1),
    )
  })
  it('按播放时间跳页，静音区间和补载前页不改变下一页边界', async () => {
    const api = axios.create(),
      mock = new MockAdapter(api),
      store = useTranscriptsStore()
    mock.onGet('/transcripts/t').reply(200, { id: 't' })
    mock.onGet('/transcripts/t/segments').reply(({ params }) => {
      const page = params.around_ms === 102000 ? 2 : params.page
      return [
        200,
        {
          page,
          total: 300,
          items: Array.from({ length: 100 }, (_, i) => ({
            start_ms: ((page - 1) * 100 + i) * 1000,
          })),
          next_start_ms: page === 3 ? null : page * 100000,
        },
      ]
    })
    await store.loadDetail(api, 't')
    await store.loadSegments(api, 't', false, undefined, 102000)
    expect(store.coversTime(99999)).toBe(false)
    expect(store.coversTime(100000)).toBe(true)
    expect(store.coversTime(199999)).toBe(true)
    expect(store.coversTime(200000)).toBe(false)
    await store.loadSegments(api, 't', 'previous')
    expect(store.coversTime(0)).toBe(true)
    expect(store.coversTime(199999)).toBe(true)
    await store.loadSegments(api, 't', true)
    expect(store.coversTime(500000)).toBe(true)
  })
  it('清空末页后保留组合筛选并退到最后一个有效页', async () => {
    const api = axios.create(),
      mock = new MockAdapter(api),
      store = useTranscriptsStore()
    mock.onGet('/transcripts').reply(({ params }) => [
      200,
      {
        page: params.page,
        total: 21,
        items: params.page === 2 ? [{ id: 'last' }] : [],
      },
    ])
    const filters = {
      folder_id: 'folder',
      tag: 'tag',
      sort: 'duration',
      recursive: false,
    }
    await store.loadList(api, 3, '关键词', filters)
    expect(mock.history.get.map((r) => r.params.page)).toEqual([3, 2])
    expect(mock.history.get[1].params).toMatchObject({
      ...filters,
      q: '关键词',
    })
    expect(store.items[0].id).toBe('last')
    expect(store.page).toBe(2)
  })
  it('路由切换保留检索上下文，切换账号立即清除', () => {
    const auth = useAuthStore(),
      store = useTranscriptsStore()
    auth.session = {
      access_token: 'a',
      refresh_token: 'r',
      user: {
        id: 'owner',
        username: 'test',
        display_name: 'test',
        role: 'user',
        must_change_password: false,
      },
    }
    store.library.q = '会议'
    store.library.anchor = 'old'
    store.page = 3
    store.clearContent()
    expect(store.page).toBe(3)
    expect(store.library.q).toBe('会议')
    auth.session.user.id = 'other'
    expect(store.library.q).toBe('')
    expect(store.library.anchor).toBe('')
    expect(store.page).toBe(1)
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
