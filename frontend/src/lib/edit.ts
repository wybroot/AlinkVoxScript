import type { Detail, Segment } from '../api/transcripts'

export function draft(row: Segment, detail: Detail) {
  return {
    id: row.id,
    text: row.text,
    start_ms: row.start_ms,
    end_ms: row.end_ms,
    speaker_label:
      detail.speakers.find((s) => s.id === row.speaker_id)?.label || '',
  }
}
export type Draft = ReturnType<typeof draft>
export const fields = ['text', 'start_ms', 'end_ms', 'speaker_label'] as const
export function changed(a: Draft, b: Draft) {
  return fields.some((k) => a[k] !== b[k])
}

export function timeError(row: Draft, duration: number) {
  if (!Number.isInteger(row.start_ms) || row.start_ms < 0)
    return '开始时间必须是非负整数'
  if (!Number.isInteger(row.end_ms) || row.end_ms <= row.start_ms)
    return '结束时间必须是大于开始时间的整数'
  if (row.end_ms > duration) return '结束时间超出录音时长'
  return ''
}

export function draftError(
  rows: { local: Draft; original: Draft; seq: number }[],
  duration: number,
) {
  for (const [index, row] of rows.entries()) {
    if (!changed(row.original, row.local)) continue
    const message = timeError(row.local, duration)
    if (message) return { seq: row.seq, message }
    if (!row.local.text.trim()) return { seq: row.seq, message: '正文不能为空' }
    const before = rows[index - 1]?.local
    const after = rows[index + 1]?.local
    if (
      (before && row.local.start_ms < before.start_ms) ||
      (after && row.local.start_ms > after.start_ms)
    )
      return { seq: row.seq, message: '开始时间与相邻段落顺序不符' }
  }
}

export function reconcile(original: Draft, local: Draft, latest: Draft) {
  const merged = { ...latest }
  const conflicting: (typeof fields)[number][] = []
  for (const key of fields) {
    if (local[key] === original[key]) continue
    if (latest[key] !== original[key] && latest[key] !== local[key])
      conflicting.push(key)
    Object.assign(merged, { [key]: local[key] })
  }
  return { merged, conflicting }
}
