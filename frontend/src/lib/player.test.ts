import { describe, expect, it } from 'vitest'
import { activeSegment, formatTime } from './player'
describe('毫秒时间轴', () => {
  const segments = [
    { id: 'a', start_ms: 0, end_ms: 1000 },
    { id: 'b', start_ms: 1000, end_ms: 2100 },
    { id: 'c', start_ms: 3000, end_ms: 4000 },
  ]
  it('边界归属、空白和末尾保持正确高亮', () => {
    expect(activeSegment(segments, 0)).toBe('a')
    expect(activeSegment(segments, 1)).toBe('b')
    expect(activeSegment(segments, 2.1)).toBeNull()
    expect(activeSegment(segments, 3.999)).toBe('c')
    expect(activeSegment(segments, 4)).toBeNull()
    expect(activeSegment([], -1)).toBeNull()
  })
  it('交叠段落优先最近开始的有效段，较短段结束后恢复前段', () => {
    const overlap = [
      { id: 'long', start_ms: 0, end_ms: 5000 },
      { id: 'short', start_ms: 1000, end_ms: 2000 },
    ]
    expect(activeSegment(overlap, 1.5)).toBe('short')
    expect(activeSegment(overlap, 3)).toBe('long')
  })
  it('保留长音频分钟并处理零时长', () => {
    expect(formatTime(600000)).toBe('10:00')
    expect(formatTime(-1)).toBe('00:00')
    expect(formatTime(3661000)).toBe('61:01')
  })
})
