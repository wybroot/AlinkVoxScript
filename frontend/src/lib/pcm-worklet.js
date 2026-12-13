/* global AudioWorkletProcessor, registerProcessor, sampleRate */
// Carry interpolation phase across render quanta, including 44.1 kHz devices.
class CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super()
    this.phase = 1
    this.previous = null
    this.frame = new Int16Array(320)
    this.count = 0
    this.port.onmessage = () => {
      if (this.count)
        this.port.postMessage(this.frame.slice(0, this.count).buffer)
      this.port.postMessage('drained')
      this.stopped = true
    }
  }
  process(inputs) {
    if (this.stopped) return false
    const channels = inputs[0]
    if (!channels.length) return true
    for (let i = 0; i < channels[0].length; i++) {
      let sample = 0
      for (const channel of channels) sample += channel[i] / channels.length
      if (this.previous === null) this.previous = sample
      while (this.phase <= 1) {
        const value = this.previous + (sample - this.previous) * this.phase
        this.frame[this.count++] = Math.round(
          Math.max(-1, Math.min(1, value)) * 32767,
        )
        if (this.count === 320) {
          this.port.postMessage(this.frame.buffer, [this.frame.buffer])
          this.frame = new Int16Array(320)
          this.count = 0
        }
        this.phase += sampleRate / 16000
      }
      this.phase--
      this.previous = sample
    }
    return true
  }
}
registerProcessor('live-capture', CaptureProcessor)
