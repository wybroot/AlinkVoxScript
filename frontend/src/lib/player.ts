import type { Segment } from '../api/transcripts'
export function activeSegment(
  segments: Pick<Segment, 'id' | 'start_ms' | 'end_ms'>[],
  seconds: number,
): string | null {
  const ms = seconds * 1000
  let lo = 0,
    hi = segments.length - 1
  // Find the newest segment that has started, including overlapping speech.
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    if (segments[mid]!.start_ms <= ms) lo = mid + 1
    else hi = mid - 1
  }
  for (let index = hi; index >= 0; index--) {
    if (ms < segments[index]!.end_ms) return segments[index]!.id
  }
  return null
}
export function formatTime(milliseconds: number) {
  const seconds = Math.floor(Math.max(0, milliseconds) / 1000)
  return `${Math.floor(seconds / 60)
    .toString()
    .padStart(2, '0')}:${(seconds % 60).toString().padStart(2, '0')}`
}
