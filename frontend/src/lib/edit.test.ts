import { expect, it } from 'vitest'
import { draftError, reconcile, timeError } from './edit'
it('checks draft ranges and points to the changed row, including the previous page', () => {
  const original = {
    id: 'a',
    text: '原稿',
    start_ms: 0,
    end_ms: 1000,
    speaker_label: '',
  }
  const local = { ...original }
  const next = { ...original, id: 'b', start_ms: 1500, end_ms: 2200 }
  const rows = [
    { seq: 100, original, local },
    { seq: 101, original: next, local: { ...next } },
  ]
  expect(draftError(rows, 2200)).toBeUndefined()
  local.text = ' '
  expect(draftError(rows, 2200)).toEqual({ seq: 100, message: '正文不能为空' })
  local.text = '修改'
  local.start_ms = 1501
  local.end_ms = 2000
  expect(draftError(rows, 2200)?.seq).toBe(100)
  local.start_ms = 1500
  expect(draftError(rows, 2200)).toBeUndefined()
  expect(timeError({ ...local, start_ms: -1 }, 2200)).toBeTruthy()
  expect(timeError({ ...local, end_ms: 2201 }, 2200)).toBeTruthy()
  expect(timeError({ ...local, end_ms: 1500 }, 2200)).toBeTruthy()
})
it('不同字段自动合并，同字段冲突保留草稿', () => {
  const row = {
    id: '1',
    text: '原文',
    start_ms: 0,
    end_ms: 1200,
    speaker_label: '',
  }
  const local = { ...row, text: '新稿' }
  const another = { ...row, speaker_label: 'A' }
  expect(reconcile(row, local, another)).toEqual({
    merged: { ...local, speaker_label: 'A' },
    conflicting: [],
  })
  expect(
    reconcile(
      row,
      { ...local, end_ms: 1500 },
      { ...another, id: 'restored', text: '对方' },
    ),
  ).toEqual({
    merged: { ...another, id: 'restored', text: '新稿', end_ms: 1500 },
    conflicting: ['text'],
  })
  expect(reconcile(row, local, local).conflicting).toEqual([])
})
