import { describe, it, expect, vi } from 'vitest'
import axios from 'axios'
import MockAdapter from 'axios-mock-adapter'
import { hashFile, mediaUrl, uploadTranscript } from './transcripts'

describe('上传校验与两段式链路', () => {
  it('开发环境的本地 MinIO 签名链接通过前端同源访问', () => {
    const path = '/voxnote/uploads/test.wav?X-Amz-Signature=a%2Bb'
    expect(mediaUrl('http://localhost:59000' + path)).toBe(path)
    expect(mediaUrl('https://storage.example' + path)).toBe(
      'https://storage.example' + path,
    )
  })
  it('标准 SHA-256 向量，逐块处理和取消', async () => {
    expect(await hashFile(new Blob(['abc']), vi.fn())).toBe(
      'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad',
    )
    const large = new Blob([new Uint8Array(5 * 1024 * 1024)])
    const progress = vi.fn()
    expect((await hashFile(large, progress)).length).toBe(64)
    expect(progress.mock.calls.map(([n]) => n)).toEqual([80, 100])
    const controller = new AbortController()
    controller.abort()
    await expect(hashFile(large, vi.fn(), controller.signal)).rejects.toThrow()
  })
  it.each([null, '', 'http://localhost:5180'])(
    '先上传、校验再创建，登录令牌只发送给代理路径 %s',
    async (origin) => {
      const proxy = origin !== null
      const api = axios.create({
          headers: { Authorization: 'Bearer private-token' },
        }),
        mock = new MockAdapter(api),
        transport = new MockAdapter(axios)
      const put = vi.fn((): [number, object] => [200, {}])
      const url = proxy
        ? origin + '/api/uploads/u/content'
        : 'https://storage.example/object?signature=opaque'
      mock.onPost('/uploads/init').reply(200, {
        upload_id: 'u',
        url,
        headers: { 'Content-Type': 'audio/wav' },
        method: 'PUT',
      })
      if (proxy) mock.onPut('/uploads/u/content').reply(put)
      else
        transport.onPut(url).reply((config) => {
          expect(config.headers?.Authorization).toBeUndefined()
          return [200, {}]
        })
      mock.onPost('/uploads/u/complete').reply(() => {
        if (proxy) expect(put).toHaveBeenCalledOnce()
        else expect(transport.history.put).toHaveLength(1)
        return [200, { file_id: 'f' }]
      })
      mock.onPost('/transcripts').reply((config) => {
        expect(mock.history.post.map((c) => c.url)).toEqual([
          '/uploads/init',
          '/uploads/u/complete',
          '/transcripts',
        ])
        expect(JSON.parse(config.data)).toMatchObject({
          file_id: 'f',
          title: 'sample.wav',
          diarize: false,
        })
        return [202, { transcript_id: 't', job_id: 'j' }]
      })
      const progress = vi.fn()
      const result = await uploadTranscript(
        api,
        new File(['abc'], 'sample.wav', { type: 'audio/wav' }),
        { title: ' ', language: 'zh' },
        progress,
        new AbortController().signal,
      )
      expect(result.transcript_id).toBe('t')
      expect(progress.mock.calls.map(([p]) => p.stage)).toContain('checking')
      transport.restore()
      mock.restore()
    },
  )
  it('初始化期间取消仍释放预留，不发起传输', async () => {
    const api = axios.create(),
      mock = new MockAdapter(api),
      controller = new AbortController()
    mock.onPost('/uploads/init').reply(() => {
      controller.abort()
      return [
        200,
        { upload_id: 'u', url: '/api/uploads/u/content', headers: {} },
      ]
    })
    mock.onDelete('/uploads/u').reply(204)
    await expect(
      uploadTranscript(
        api,
        new File(['x'], 'a.wav'),
        { title: 'A', language: 'zh' },
        vi.fn(),
        controller.signal,
      ),
    ).rejects.toThrow()
    expect(mock.history.put).toHaveLength(0)
    expect(mock.history.delete.map((r) => r.url)).toEqual(['/uploads/u'])
  })
  it('上传校验失败不会创建转写', async () => {
    const api = axios.create(),
      mock = new MockAdapter(api)
    mock.onPost('/uploads/init').reply(200, {
      upload_id: 'u',
      url: '/api/uploads/u/content',
      headers: {},
    })
    mock.onPut('/uploads/u/content').reply(204)
    mock
      .onPost('/uploads/u/complete')
      .reply(415, { code: 'FILE_FORMAT_UNSUPPORTED' })
    await expect(
      uploadTranscript(
        api,
        new File(['x'], 'bad.wav'),
        { title: 'Bad', language: 'zh' },
        vi.fn(),
        new AbortController().signal,
      ),
    ).rejects.toThrow()
    expect(mock.history.post.map((c) => c.url)).not.toContain('/transcripts')
    expect(mock.history.delete.map((r) => r.url)).toEqual(['/uploads/u'])
  })
})
