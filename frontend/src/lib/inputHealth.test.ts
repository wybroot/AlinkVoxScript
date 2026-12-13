import { expect, it } from 'vitest'
import { inputHealth } from './inputHealth'

it('distinguishes muted, missing and zero frames, and recovers on sound', () => {
  const monitor = inputHealth()
  monitor.reset(100)
  expect(monitor.status(3099, false)).toBe('ok')
  expect(monitor.status(3100, false)).toBe('stalled')
  expect(monitor.status(3100, true)).toBe('muted')
  monitor.frame(5100, 0)
  expect(monitor.status(5100, false)).toBe('silent')
  monitor.frame(5120, 1)
  expect(monitor.status(5120, false)).toBe('ok')
  monitor.reset(10000)
  expect(monitor.status(10000, false)).toBe('ok')
})

it('counts only sent PCM since the last server advance or device switch', () => {
  const monitor = inputHealth()
  monitor.reset(0)
  monitor.frame(10000, 100)
  expect(monitor.receipt(0)).toBe(false)
  monitor.sent(249 * 640)
  expect(monitor.receipt(0)).toBe(false)
  monitor.sent(640)
  expect(monitor.receipt(0)).toBe(true)
  expect(monitor.receipt(5000)).toBe(false)
  monitor.sent(250 * 640)
  expect(monitor.receipt(5000)).toBe(true)
  monitor.reset(15000)
  expect(monitor.receipt(0)).toBe(false)
})
