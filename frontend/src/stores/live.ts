import { defineStore } from 'pinia'
import type { AxiosInstance } from 'axios'

export interface Caption {
  seq: number
  text: string
  start_ms: number
  end_ms: number
  revised?: boolean
}
export const streamIssues = {
  timeout: '15 秒未收到完整音频帧，请检查设备和网络。',
  unavailable: '服务器无法启动音频采集，请检查 FFmpeg。',
  no_audio: '未收到可解码的音频，请检查流地址、凭据和音轨。',
  disconnected: '音频传输已中断。',
}
export interface LiveInfo {
  stream_issue?: keyof typeof streamIssues | null
  id: string
  title: string
  host_id: string
  language: string
  status: 'idle' | 'live' | 'ending' | 'ended' | 'failed'
  transcript_id: string | null
  save_audio: boolean
  source_type?: 'browser' | 'agent' | 'stream' | null
  stream_status?: 'connecting' | 'receiving' | 'reconnecting' | null
  received_ms?: number | null
  capture_connected?: boolean | null
}
export interface LiveEvent extends Caption {
  type: string
  status: LiveInfo['status']
  segments: Caption[]
  failed?: boolean
}

export const useLiveStore = defineStore('live', {
  state: () => ({
    rows: [] as Caption[],
    partial: '',
    last: 0,
    status: 'idle' as LiveInfo['status'],
    active: '',
    revision: 0,
  }),
  actions: {
    open(id: string) {
      this.$reset()
      this.active = id
    },
    merge(rows: Caption[]) {
      for (const row of rows) {
        if (row.seq > this.last) {
          this.rows.push(row)
          this.last = row.seq
          this.partial = ''
        } else {
          const existing = this.rows.find((r) => r.seq === row.seq)
          if (!existing) {
            // A live final can overtake an HTTP backlog page.
            const index = this.rows.findIndex((r) => r.seq > row.seq)
            if (index > 0 || (index === 0 && this.rows.length < 500))
              this.rows.splice(index, 0, row)
            continue
          }
          if (
            row.end_ms > existing.end_ms ||
            (row.end_ms === existing.end_ms && row.revised && !existing.revised)
          ) {
            if (row.seq === this.last) this.partial = ''
            Object.assign(existing, row)
          }
        }
      }
      if (this.rows.length > 500) this.rows.splice(0, this.rows.length - 500)
    },
    receive(e: LiveEvent) {
      if (e.type === 'backlog') this.merge(e.segments)
      if (e.type === 'seg_partial') {
        const latest = this.rows.at(-1)
        if (latest && e.seq === latest.seq) {
          if (e.end_ms > latest.end_ms && e.text.startsWith(latest.text))
            this.partial = e.text.slice(latest.text.length).trimStart()
        } else if (!e.seq || e.seq > this.last) this.partial = e.text
      }
      if (e.type === 'seg_final') this.merge([e])
      if (e.type === 'seg_revise') {
        const row = this.rows.find((r) => r.seq === e.seq)
        if (row) {
          row.text = e.text
          row.revised = true
          this.revision = e.seq
        }
      }
      if (['session_state', 'state'].includes(e.type)) this.status = e.status
      if (e.type === 'session_ended') {
        this.status = e.failed ? 'failed' : 'ended'
        this.partial = ''
      }
    },
    async sync(api: AxiosInstance, since?: number) {
      const id = this.active
      const rows = this.rows
      let cursor = since ?? Math.max(this.last - 2, 0)
      while (id && this.active === id && rows === this.rows) {
        const { data } = await api.get<{
          segments: Caption[]
          has_more: boolean
        }>('/live-sessions/' + id + '/segments', {
          params: { since_seq: cursor, limit: 500 },
        })
        if (id !== this.active || rows !== this.rows) return
        this.merge(data.segments)
        if (!data.has_more || !data.segments.length) return
        const next = data.segments[data.segments.length - 1].seq
        if (next <= cursor) return
        cursor = next
      }
    },
  },
})
