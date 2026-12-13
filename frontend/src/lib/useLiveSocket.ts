import { onBeforeUnmount, ref } from 'vue'
import type { LiveEvent } from '../stores/live'

interface Options {
  url: () => string
  protocols: () => string[]
  receive: (event: LiveEvent) => void
  disconnected: (code: number, elapsed: number) => boolean
  reconnect?: () => Promise<void>
}
export function useLiveSocket(options: Options) {
  const connected = ref(false)
  let socket: WebSocket | undefined,
    timer: ReturnType<typeof setTimeout> | undefined
  let disconnectedAt = 0,
    attempt = 0,
    epoch = 0
  function stop() {
    epoch++
    clearTimeout(timer)
    connected.value = false
    socket?.close()
    socket = undefined
  }
  function send(data: ArrayBuffer | string) {
    if (socket?.readyState !== WebSocket.OPEN || socket.bufferedAmount > 960000)
      return false
    socket.send(data)
    return true
  }
  function connect(retrying = false) {
    stop()
    if (!retrying) {
      attempt = 0
      disconnectedAt = 0
    }
    const version = epoch
    const url = new URL(options.url(), location.origin)
    url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
    function retry(code: number) {
      if (version !== epoch) return
      connected.value = false
      disconnectedAt ||= Date.now()
      if (!options.disconnected(code, Date.now() - disconnectedAt)) return
      const delay =
        Math.min(30000, 1000 * 2 ** Math.min(attempt++, 5)) *
        (0.9 + 0.2 * Math.random())
      timer = setTimeout(async () => {
        try {
          await options.reconnect?.()
        } catch {
          retry(1006)
          return
        }
        if (version === epoch) connect(true)
      }, delay)
    }
    try {
      socket = new WebSocket(url, options.protocols())
    } catch {
      retry(1006)
      return
    }
    socket.onmessage = ({ data }) => {
      if (version !== epoch) return
      const event = JSON.parse(data) as LiveEvent
      if (event.type === 'ping') {
        send('{"type":"pong"}')
        return
      }
      if (event.type === 'session_state' || event.type === 'state') {
        connected.value = true
        attempt = 0
        disconnectedAt = 0
      }
      options.receive(event)
    }
    socket.onclose = (event) => retry(event.code)
  }
  onBeforeUnmount(stop)
  return { connect, connected, send, stop }
}
