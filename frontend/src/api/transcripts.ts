import axios, { type AxiosInstance } from 'axios'
import { createSHA256 } from 'hash-wasm'
export interface Page<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}
export interface Tag {
  id: string
  name: string
  color: string
}
export interface Transcript {
  match_seq?: number | null
  active_session_id?: string | null
  tags: Tag[]
  folder_id: string | null
  id: string
  title: string
  owner_id: string
  source_type: string
  status: 'queued' | 'processing' | 'done' | 'failed'
  duration_ms: number
  char_count: number
  created_at: string
  updated_at: string
}
export interface Job {
  id: string
  status: 'queued' | 'running' | 'done' | 'failed' | 'canceled'
  progress: number
  error: string | null
}
export interface Detail extends Transcript {
  can_retry: boolean
  audio_saved: boolean
  current_version: number
  locked: boolean
  language: string
  my_permission: 'owner' | 'view' | 'edit'
  latest_job: Job | null
  speakers: {
    id: string
    label: string
    display_name: string | null
    color: string
  }[]
}
export interface Segment {
  id: string
  seq: number
  start_ms: number
  end_ms: number
  text: string
  speaker_id: string | null
}
export interface UploadProgress {
  stage: 'hashing' | 'uploading' | 'checking' | 'creating'
  percent: number
}
export async function hashFile(
  file: Blob,
  onProgress: (percent: number) => void,
  signal?: AbortSignal,
) {
  const hash = await createSHA256()
  hash.init()
  const chunkSize = 4 * 1024 * 1024
  for (let offset = 0; offset < file.size; offset += chunkSize) {
    signal?.throwIfAborted()
    hash.update(
      new Uint8Array(
        await file.slice(offset, offset + chunkSize).arrayBuffer(),
      ),
    )
    onProgress(
      Math.round((Math.min(offset + chunkSize, file.size) * 100) / file.size),
    )
  }
  signal?.throwIfAborted()
  return hash.digest('hex')
}
export function mediaUrl(url: string) {
  if (import.meta.env.DEV || import.meta.env.VITE_LAN_HTTPS_PORT)
    return url.replace(/^http:\/\/localhost:\d+(?=\/voxnote\/)/, '')
  return url
}
export async function uploadTranscript(
  api: AxiosInstance,
  file: File,
  fields: {
    title: string
    language: string
    folder_id?: string
    diarize?: boolean
  },
  onProgress: (progress: UploadProgress) => void,
  signal: AbortSignal,
) {
  onProgress({ stage: 'hashing', percent: 0 })
  const sha256 = await hashFile(
    file,
    (percent) => onProgress({ stage: 'hashing', percent }),
    signal,
  )
  const { data: receipt } = await api.post<{
    upload_id: string
    url: string
    method: 'PUT'
    headers: Record<string, string>
  }>('/uploads/init', {
    filename: file.name,
    size_bytes: file.size,
    sha256,
    content_type: file.type || 'application/octet-stream',
  })
  // Keep the init response even on cancellation: it identifies the reservation.
  let completed: { file_id: string }
  try {
    signal.throwIfAborted()
    onProgress({ stage: 'uploading', percent: 0 })
    const options = {
      headers: receipt.headers,
      signal,
      timeout: 0,
      onUploadProgress: (event: { loaded: number; total?: number }) =>
        onProgress({
          stage: 'uploading',
          percent: Math.min(
            100,
            Math.round((event.loaded * 100) / (event.total || file.size)),
          ),
        }),
    }
    const uploadPath = receipt.url.replace(
      /^https?:\/\/[^/]+(?=\/api\/uploads\/)/,
      '',
    )
    if (uploadPath === '/api/uploads/' + receipt.upload_id + '/content') {
      await api.put(uploadPath.slice(4), file, options)
    } else {
      // Signed upload capabilities never receive our login token/interceptors.
      await axios.create().put(mediaUrl(receipt.url), file, options)
    }
    signal.throwIfAborted()
    onProgress({ stage: 'checking', percent: 100 })
    completed = (
      await api.post<{ file_id: string }>(
        `/uploads/${receipt.upload_id}/complete`,
        {},
        { signal, timeout: 120000 },
      )
    ).data
  } catch (cause) {
    // A disconnected client can still rely on the reservation expiring.
    await api
      .delete('/uploads/' + receipt.upload_id, { timeout: 5000 })
      .catch(() => undefined)
    throw cause
  }
  onProgress({ stage: 'creating', percent: 100 })
  const { data } = await api.post<{ transcript_id: string; job_id: string }>(
    '/transcripts',
    {
      file_id: completed.file_id,
      title: fields.title.trim() || file.name,
      language: fields.language,
      ...(fields.folder_id ? { folder_id: fields.folder_id } : {}),
      diarize: fields.diarize ?? false,
    },
    { signal },
  )
  return data
}
