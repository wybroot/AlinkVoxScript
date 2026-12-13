import { it, expect, vi, afterEach } from 'vitest'
import source from './pcm-worklet.js?raw'

afterEach(() => {
  vi.unstubAllGlobals()
})
it.each([16000, 44100, 48000])(
  '跨 128 样本块重采样 %i Hz，并排空不足 20ms 的尾帧',
  (rate) => {
    const frames: Int16Array[] = []
    const port = {
      onmessage: () => {},
      postMessage: (data: ArrayBuffer | string) => {
        if (typeof data !== 'string') frames.push(new Int16Array(data))
      },
    }
    vi.stubGlobal(
      'AudioWorkletProcessor',
      class {
        port = port
      },
    )
    vi.stubGlobal('sampleRate', rate)
    const register = vi.fn()
    vi.stubGlobal('registerProcessor', register)
    new Function(source)()
    const processor = new register.mock.calls[0][1]()
    const size = rate / 20
    for (let i = 0; i < size; i += 128) {
      const block = Float32Array.from(
        { length: Math.min(128, size - i) },
        (_, j) => (i + j) / size,
      )
      processor.process([[block]])
    }
    port.onmessage()
    expect(frames.map((f) => f.length)).toEqual([320, 320, 160])
    expect(frames[0][1]).toBeCloseTo(Math.round(32767 / 800), 0)
    expect(frames[2][159]).toBeCloseTo(Math.round((32767 * 799) / 800), 0)
  },
)
