import { expect, it } from 'vitest'
import { reconcile } from './edit'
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
    conflict: false,
  })
  expect(reconcile(row, local, { ...another, text: '对方' }).conflict).toBe(
    true,
  )
  expect(reconcile(row, local, local).conflict).toBe(false)
})
