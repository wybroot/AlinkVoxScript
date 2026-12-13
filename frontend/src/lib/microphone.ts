import processor from './pcm-worklet.js?url'

export async function microphone(
  id: string,
  onFrame: (pcm: ArrayBuffer) => void,
  onLost: () => void,
) {
  if (!navigator.mediaDevices?.getUserMedia || !window.AudioContext)
    throw new Error('unsupported')
  let context: AudioContext
  try {
    context = new AudioContext({ sampleRate: 16000 })
  } catch {
    context = new AudioContext()
  }
  let stream: MediaStream | undefined, worklet: AudioWorkletNode | undefined
  let drained: (() => void) | undefined
  function close() {
    worklet?.disconnect()
    stream?.getTracks().forEach((track) => track.stop())
    if (context.state !== 'closed') void context.close()
  }
  try {
    await context.resume()
    stream = await navigator.mediaDevices.getUserMedia({
      audio: id ? { deviceId: { exact: id } } : true,
    })
    const track = stream.getAudioTracks()[0]
    track.onended = onLost
    await context.audioWorklet.addModule(processor)
    const source = context.createMediaStreamSource(stream)
    worklet = new AudioWorkletNode(context, 'live-capture')
    worklet.port.onmessage = ({ data }) => {
      if (data === 'drained') drained?.()
      else onFrame(data)
    }
    source.connect(worklet)
    worklet.connect(context.destination)
    return {
      name: track.label.slice(0, 128),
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
