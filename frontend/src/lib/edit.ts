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

export function reconcile(original: Draft, local: Draft, latest: Draft) {
  const merged = { ...latest }
  let conflict = false
  for (const key of fields) {
    if (local[key] === original[key]) continue
    if (latest[key] !== original[key] && latest[key] !== local[key])
      conflict = true
    Object.assign(merged, { [key]: local[key] })
  }
  return { merged, conflict }
}
