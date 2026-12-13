import { createPinia, setActivePinia } from 'pinia'
import { expect, it, vi } from 'vitest'
import type { AxiosInstance } from 'axios'
import { useLiveStore, type LiveEvent } from './live'
it('同一句累计确认原位覆盖，补拉旧稿不倒退，预览只显示增量', () => {
  setActivePinia(createPinia())
  const store = useLiveStore()
  const first = { ...row(1), text: '开会' }
  store.merge([first])
  store.receive({
    ...first,
    type: 'seg_partial',
    text: '开会讨论',
    end_ms: 40,
  } as LiveEvent)
  expect(store.partial).toBe('讨论')
  store.receive({
    ...first,
    type: 'seg_final',
    text: '开会讨论项目',
    end_ms: 50,
  } as LiveEvent)
  store.merge([{ ...row(1), text: '开会' }])
  expect(store.rows.map((r) => r.text)).toEqual(['开会讨论项目'])
  expect(store.partial).toBe('')
})
const row = (seq: number) => ({
  seq,
  text: String(seq),
  start_ms: seq * 10,
  end_ms: seq * 10 + 10,
})
it('实时段先到，补拉仍按序补洞，不重复也不覆盖修订', async () => {
  setActivePinia(createPinia())
  const store = useLiveStore()
  store.open('meeting')
  store.merge([row(1)])
  const api = {
    get: vi.fn().mockResolvedValue({
      data: { segments: [row(1), row(2), row(3), row(4)], has_more: false },
    }),
  } as unknown as AxiosInstance
  const request = store.sync(api)
  store.receive({ ...row(4), type: 'seg_final' } as LiveEvent)
  store.receive({ ...row(4), type: 'seg_revise', text: '修订' } as LiveEvent)
  await request
  expect(store.rows.map((r) => r.text)).toEqual(['1', '2', '3', '修订'])
  expect(store.last).toBe(4)
})
it('相同会话重新进入不接收前次请求，分页游标停滞会中止', async () => {
  setActivePinia(createPinia())
  const store = useLiveStore()
  store.open('a')
  const get = vi
    .fn()
    .mockResolvedValue({ data: { segments: [row(1)], has_more: true } })
  const api = { get } as unknown as AxiosInstance
  const request = store.sync(api)
  store.open('a')
  await request
  expect(store.rows).toEqual([])
  await store.sync(api)
  expect(get).toHaveBeenCalledTimes(3)
  expect(store.rows).toHaveLength(1)
})
it('确认稿去重，回填按序列替换，结束清除临时稿', () => {
  setActivePinia(createPinia())
  const store = useLiveStore()
  store.merge(Array.from({ length: 501 }, (_, i) => row(i + 1)))
  store.merge([row(501)])
  expect(store.rows).toHaveLength(500)
  expect(store.rows[0].seq).toBe(2)
  store.receive({ ...row(501), type: 'seg_revise', text: '修订' } as LiveEvent)
  expect(store.rows.at(-1)?.text).toBe('修订')
  store.receive({ type: 'seg_partial', text: '预览' } as LiveEvent)
  expect(store.partial).toBe('预览')
  store.receive({ type: 'session_ended' } as LiveEvent)
  expect(store.partial).toBe('')
  expect(store.status).toBe('ended')
})
it('补拉重叠两段并分页，旧会话的迟到响应不污染新会话', async () => {
  setActivePinia(createPinia())
  const store = useLiveStore()
  store.open('a')
  store.merge([row(1), row(2), row(3)])
  const get = vi
    .fn()
    .mockResolvedValueOnce({
      data: {
        segments: [{ ...row(2), text: '更新', revised: true }, row(3), row(4)],
        has_more: true,
      },
    })
    .mockResolvedValue({ data: { segments: [row(5)], has_more: false } })
  const api = { get } as unknown as AxiosInstance
  await store.sync(api)
  expect(get.mock.calls.map((c) => c[1].params.since_seq)).toEqual([1, 4])
  expect(store.rows.map((r) => r.text)).toEqual(['1', '更新', '3', '4', '5'])
  const late = store.sync(api)
  store.open('b')
  await late
  expect(store.rows).toEqual([])
})
