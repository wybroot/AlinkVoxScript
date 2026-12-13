export function inputHealth() {
  let lastFrame = 0
  let lastSound = 0
  let lastReceipt = 0
  let sentAtReceipt = 0
  let sent = 0
  return {
    reset(now: number) {
      lastFrame = lastSound = now
      lastReceipt = sentAtReceipt = sent = 0
    },
    frame(now: number, peak: number) {
      lastFrame = now
      if (peak > 0) lastSound = now
    },
    status(now: number, muted: boolean) {
      if (muted) return 'muted'
      if (now - lastFrame >= 3000) return 'stalled'
      if (now - lastSound >= 5000) return 'silent'
      return 'ok'
    },
    sent(bytes: number) {
      sent += bytes
    },
    // Compare progress, not wall clocks. Paused and unsent audio don't count.
    receipt(ms: number) {
      if (ms !== lastReceipt) {
        lastReceipt = ms
        sentAtReceipt = sent
      }
      return sent - sentAtReceipt >= 16000 * 2 * 5
    },
  }
}
