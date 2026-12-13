import processor from './pcm-worklet.js?url'

// Browsers may leave a permission prompt open after the page cancels a request.
function waitForInput<T>(
  pending: Promise<T>,
  signal: AbortSignal,
  discard?: (value: T) => void,
) {
  return new Promise<T>((resolve, reject) => {
    const cancel = () => reject(signal.reason)
    if (signal.aborted) cancel()
    else signal.addEventListener('abort', cancel, { once: true })
    pending.then(
      (value) => {
        signal.removeEventListener('abort', cancel)
        if (signal.aborted) discard?.(value)
        else resolve(value)
      },
      (error) => {
        signal.removeEventListener('abort', cancel)
        reject(error)
      },
    )
  })
}

function stopTracks(stream: MediaStream) {
  stream.getTracks().forEach((track) => track.stop())
}

function requestStream(signal: AbortSignal, id = '') {
  return waitForInput(
    navigator.mediaDevices.getUserMedia({
      audio: id ? { deviceId: { exact: id } } : true,
    }),
    signal,
    stopTracks,
  )
}

export async function inputDevices(
  signal?: AbortSignal,
  requestAccess = false,
) {
  const media = navigator.mediaDevices
  if (!media?.enumerateDevices) return []
  // Some browsers expose labels and distinct IDs only while capturing.
  const probe =
    signal && requestAccess ? await requestStream(signal) : undefined
  try {
    const pending = media.enumerateDevices()
    const entries = await (signal ? waitForInput(pending, signal) : pending)
    return entries
      .filter(
        (d) =>
          d.kind === 'audioinput' && d.deviceId && d.deviceId !== 'default',
      )
      .map((d, i) => ({
        value: d.deviceId,
        label: d.label || '音频输入 ' + (i + 1),
        name: d.label,
      }))
  } finally {
    if (probe) stopTracks(probe)
  }
}

export function microphoneError(error: unknown) {
  switch ((error as { name?: string })?.name) {
    case 'NotAllowedError':
    case 'SecurityError':
      return '麦克风权限被拒绝，请在浏览器站点权限和系统隐私设置中允许使用麦克风。'
    case 'OverconstrainedError':
    case 'NotFoundError':
      return '找不到所选麦克风，请检查设备连接或选择系统默认麦克风。'
    case 'NotReadableError':
    case 'AbortError':
      return '麦克风无法读取，请检查设备是否被其他程序独占。'
    case 'TimeoutError':
      return '设备已打开，但未收到音频帧。请重新选择输入设备或重新试音。'
    default:
      return '无法启动音频处理，请检查浏览器是否支持 AudioWorklet。'
  }
}

export async function microphone(
  id: string,
  signal: AbortSignal,
  onFrame: (pcm: ArrayBuffer) => void,
  onLost: () => void,
) {
  if (!navigator.mediaDevices?.getUserMedia || !window.AudioContext)
    throw new Error('unsupported')
  // Use the native rate; the worklet converts the graph to 16 kHz.
  const context = new AudioContext()
  let stream: MediaStream | undefined, worklet: AudioWorkletNode | undefined
  let drained: (() => void) | undefined
  let firstFrameTimer = 0
  function close() {
    clearTimeout(firstFrameTimer)
    if (worklet) worklet.port.onmessage = null
    worklet?.disconnect()
    stream?.getTracks().forEach((track) => {
      track.onended = null
      track.stop()
    })
    if (context.state !== 'closed') void context.close()
  }
  try {
    // Request permission during the click even if audio playback is suspended.
    void context.resume().catch(() => {})
    stream = await requestStream(signal, id)
    const track = stream.getAudioTracks()[0]
    const actual = track?.getSettings().deviceId
    if (!track || (id && actual && actual !== id))
      throw new DOMException('Selected microphone unavailable', 'NotFoundError')
    await waitForInput(context.audioWorklet.addModule(processor), signal)
    const source = context.createMediaStreamSource(stream)
    worklet = new AudioWorkletNode(context, 'live-capture')
    const firstFrame = new Promise<void>((resolve, reject) => {
      firstFrameTimer = window.setTimeout(
        () => reject(new DOMException('No PCM', 'TimeoutError')),
        5000,
      )
      worklet!.port.onmessage = ({ data }) => {
        if (data === 'drained') drained?.()
        else {
          clearTimeout(firstFrameTimer)
          resolve()
          onFrame(data)
        }
      }
    })
    source.connect(worklet)
    worklet.connect(context.destination)
    await waitForInput(firstFrame, signal)
    if (track.readyState !== 'live')
      throw new DOMException('Input disconnected', 'NotFoundError')
    track.onended = onLost
    return {
      name: track.label.slice(0, 128),
      get muted() {
        return track.muted
      },
      close,
      async drain() {
        await new Promise<void>((resolve) => {
          drained = resolve
          worklet?.port.postMessage('stop')
          setTimeout(resolve, 500)
        })
        close()
      },
    }
  } catch (e) {
    close()
    throw e
  }
}
