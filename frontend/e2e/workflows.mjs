/* global document, localStorage, URL */
import process from 'node:process'
import { Buffer } from 'node:buffer'
import assert from 'node:assert/strict'
const { chromium } = await import(
  process.env.PLAYWRIGHT_MODULE || '/pw/node_modules/playwright-core/index.mjs'
)
const browser = await chromium.launch({
  args: ['--no-sandbox'],
  executablePath:
    process.env.CHROMIUM_PATH ||
    '/ms-playwright/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell',
})
const base = process.env.BASE_URL || 'http://localhost:5180'
// Three minutes of 8 kHz mono PCM for the browser's native seek events.
const pcm = Buffer.alloc(180 * 8000, 128)
const header = Buffer.from(
  '524946460000000057415645666d74201000000001000100401f0000401f0000010008006461746100000000',
  'hex',
)
header.writeUInt32LE(pcm.length + 36, 4)
header.writeUInt32LE(pcm.length, 40)
const wav = Buffer.concat([header, pcm])
try {
  for (const width of [1280, 375]) {
    const page = await browser.newPage({ viewport: { width, height: 850 } })
    page.setDefaultTimeout(6000)
    const errors = []
    page.on('pageerror', (e) => errors.push(e.message))
    await page.addInitScript(() =>
      localStorage.setItem(
        'auth',
        JSON.stringify({
          access_token: 'test',
          refresh_token: 'test',
          user: { id: 'me', display_name: '会议记录员', role: 'admin' },
        }),
      ),
    )
    const item = {
      id: 'one',
      owner_id: 'me',
      title: '本周例会',
      status: 'failed',
      source_type: 'live',
      audio_saved: false,
      speakers: [],
      tags: [],
      duration_ms: 0,
      char_count: 0,
      created_at: '2026-01-01T00:00:00Z',
      my_permission: 'owner',
    }
    const live = {
      ...item,
      id: 'two',
      title: '进行中',
      status: 'processing',
      source_type: 'live',
      active_session_id: 'session',
    }
    let preference = null,
      deleted = false
    let retried = false
    const rows = Array.from({ length: 175 }, (_, i) => ({
      id: 'hit' + (i + 1),
      seq: i + 1,
      start_ms: (i + 1) * 1000,
      end_ms: (i + 1) * 1000 + 900,
      speaker_id: null,
      text: i === 174 ? '验收 A 验收 B' : i === 4 ? '验收' : '讨论内容',
    }))
    let changes = []
    let signed = 0,
      exports = 0,
      polls = 0
    await page.route(base + '/test.wav*', (route) => {
      const range = route.request().headers().range
      const start = Number(range?.match(/bytes=(\d+)/)?.[1] ?? 0)
      return route.fulfill({
        status: range ? 206 : 200,
        headers: {
          'accept-ranges': 'bytes',
          ...(range && {
            'content-range':
              'bytes ' + start + '-' + (wav.length - 1) + '/' + wav.length,
          }),
        },
        contentType: 'audio/wav',
        body: wav.subarray(start),
      })
    })
    let audioStarted
    const audioRequest = new Promise((resolve) => {
      audioStarted = resolve
    })
    await page.route(base + '/api/**', async (route) => {
      const req = route.request(),
        path = new URL(req.url()).pathname
      let json = []
      if (path === '/api/transcripts/file')
        json = {
          ...item,
          id: 'file',
          source_type: 'upload',
          can_retry: !retried,
          status: retried ? 'queued' : 'failed',
          latest_job: {
            id: retried ? 'next' : 'old',
            status: retried ? 'queued' : 'failed',
            error: retried ? null : 'ENGINE_UNAVAILABLE',
            progress: 0,
          },
        }
      if (path === '/api/jobs/old/retry' && req.method() === 'POST') {
        retried = true
        json = { job_id: 'next', transcript_id: 'file' }
      }
      if (path === '/api/transcripts/long/audio') {
        audioStarted()
        json = {
          url: '/test.wav?request=' + ++signed,
          expires_at: new Date(Date.now() + 3600000).toISOString(),
        }
      } else if (path.endsWith('/audio'))
        errors.push('unexpected playback request')
      if (path === '/api/transcripts/long/export') {
        exports++
        json = { job_id: 'export' }
      }
      if (path === '/api/jobs/export') {
        if (++polls === 1) return route.abort('failed')
        json = {
          status: 'done',
          progress: 100,
          download_url: '/api/exports/test',
        }
      }
      if (path.endsWith('/segments'))
        json = {
          items: [
            {
              id: 'line',
              seq: 1,
              start_ms: 0,
              end_ms: 1000,
              text: '中断前的字幕',
            },
          ],
          total: 1,
          page: 1,
          page_size: 100,
        }
      if (path === '/api/me/summary-preference') {
        if (req.method() === 'PUT') preference = req.postDataJSON().trigger
        json = { trigger: preference, default: 'manual' }
      }
      if (path === '/api/transcripts')
        json = {
          items: deleted ? [live] : [item, live],
          total: deleted ? 1 : 2,
          page: 1,
          page_size: 20,
        }
      if (path === '/api/transcripts/long')
        json = {
          ...item,
          id: 'long',
          audio_saved: true,
          status: 'done',
          current_version: 1,
          duration_ms: 500000,
        }
      if (path === '/api/transcripts/long/matches') {
        assert.deepEqual(req.postDataJSON(), { q: '验收' })
        json = [
          { seq: 5, count: 1 },
          { seq: 175, count: 2 },
        ]
      }
      if (path === '/api/transcripts/long/segments' && req.method() === 'PUT') {
        changes = req.postDataJSON().changes
        for (const change of changes)
          Object.assign(
            rows.find((row) => row.id === change.id),
            change,
          )
        json = { version: 2 }
      } else if (path === '/api/transcripts/long/segments') {
        await audioRequest
        const params = new URL(req.url()).searchParams
        const number = params.has('around_ms')
          ? Number(params.get('around_ms')) >= 101000
            ? 2
            : 1
          : params.has('around_seq')
            ? Math.ceil(Number(params.get('around_seq')) / 100)
            : Number(params.get('page') || 1)
        json = {
          items: rows.slice((number - 1) * 100, number * 100),
          total: 175,
          next_start_ms: number === 1 ? 101000 : null,
          page: number,
          page_size: 100,
        }
      }
      if (path === '/api/transcripts/one') {
        if (req.method() === 'PATCH') item.title = req.postDataJSON().title
        if (req.method() === 'DELETE') deleted = true
        json = item
      }
      return route.fulfill({ json })
    })
    const click = (name) =>
      page.getByRole('button', { name, exact: true }).click()
    let quota = 10,
      released = false
    await page.route(base + '/api/uploads/**', async (route) => {
      const path = new URL(route.request().url()).pathname
      if (path.endsWith('/limits'))
        return route.fulfill({
          json: {
            used_bytes: 0,
            reserved_bytes: 0,
            quota_bytes: quota,
            max_file_bytes: wav.length,
          },
        })
      if (path.endsWith('/init'))
        return route.fulfill({
          json: { upload_id: 'u', url: '/api/uploads/u/content', headers: {} },
        })
      if (path.endsWith('/content')) {
        await page.waitForTimeout(1500)
        return route.fulfill({ status: 204 })
      }
      assert.equal(route.request().method(), 'DELETE')
      released = true
      return route.fulfill({ status: 204 })
    })
    await page.goto(base)
    await click('上传文件')
    await page
      .getByLabel('音频或视频文件')
      .setInputFiles({ name: 'cancel.wav', mimeType: 'audio/wav', buffer: wav })
    await page.getByText(/剩余空间不足/).waitFor()
    assert.ok(await page.getByRole('button', { name: '开始转写' }).isDisabled())
    quota = wav.length
    await click('刷新配额')
    const put = page.waitForRequest((r) =>
      r.url().endsWith('/uploads/u/content'),
    )
    await click('开始转写')
    await put
    await click('取消上传')
    await page.getByText('已取消上传。').waitFor()
    assert.ok(released)
    await click('关闭')
    assert.equal(
      await page.getByRole('link', { name: /返回主持台/ }).getAttribute('href'),
      '/live/session',
    )
    await click('个人偏好')
    await page.getByText('自动生成会议纪要').click()
    await click('保存偏好')
    await page.getByText('个人偏好已保存').waitFor()
    assert.equal(preference, 'auto')
    await page.getByText('本周例会', { exact: true }).click()
    await page.getByText('中断前的字幕').waitFor()
    assert.equal(await page.getByText('返回工作台重新上传').count(), 0)
    await click('修改标题')
    await page.getByLabel('新标题').fill('产品例会')
    await click('保存标题')
    await page.getByRole('heading', { name: '产品例会' }).waitFor()
    await click('删除转写')
    await click('取消')
    assert.equal(deleted, false)
    await click('删除转写')
    await page.getByRole('button', { name: '确认删除' }).waitFor()
    assert.ok(
      await page.evaluate(
        () =>
          document.documentElement.scrollWidth <=
          document.documentElement.clientWidth,
      ),
    )
    await click('确认删除')
    await page.waitForURL(base + '/')
    assert.equal(deleted, true)
    await page.goto(base + '/transcripts/file')
    await click('重新转写')
    await page.getByText('任务已排队，请稍候。').waitFor()
    assert.equal(retried, true)
    await page.goto(base + '/transcripts/long?seq=175')
    await page.locator('.matched[data-seq="175"]').waitFor()
    const audio = page.locator('audio')
    await page.waitForFunction(
      () => document.querySelector('audio')?.duration === 180,
    )
    const seek = (seconds) =>
      audio.evaluate((el, t) => {
        el.currentTime = t
        return new Promise((resolve) =>
          el.addEventListener('seeked', () => resolve(true), { once: true }),
        )
      }, seconds)
    await seek(5.2)
    assert.equal(await audio.evaluate((el) => el.currentTime), 5.2)
    await page.locator('.active[data-seq="5"]').waitFor()
    await page.getByText('跟随播放').click()
    await seek(175.2)
    assert.equal(await page.locator('[data-seq="5"]').count(), 1)
    await page.getByText('跟随播放').click()
    await page.locator('.active[data-seq="175"]').waitFor()
    await page.getByLabel('稿内查找').fill('验收')
    await click('查找')
    await page.locator('[data-seq="5"] mark.current').waitFor()
    await click('下一处')
    await page.locator('[data-seq="175"] mark.current').waitFor()
    await click('下一处')
    await page.getByText('3 / 3', { exact: true }).waitFor()
    await page.locator('[data-seq="175"] mark.current:nth-of-type(2)').waitFor()
    await click('编辑段落')
    const draft = page.getByLabel('段落 175')
    await draft.fill('未保存内容')
    const saveBar = page.locator('.save-actions')
    assert.ok(
      await saveBar.evaluate((bar) => {
        const [cancel, save] = bar.querySelectorAll('button')
        return (
          cancel.offsetTop === save.offsetTop &&
          bar.getBoundingClientRect().right <=
            document.documentElement.clientWidth
        )
      }),
    )
    const end = page.locator('#edit-line-175 input[type=number]').last()
    await end.fill('175000')
    await click('保存修改')
    await page.getByText(/第 175 段：结束时间/).waitFor()
    assert.equal(changes.length, 0)
    await end.fill('175480')
    await click('回听第 175 段')
    await page.waitForFunction(() => {
      const el = document.querySelector('audio')
      return el.paused && el.currentTime >= 175.48
    })
    assert.ok(await audio.evaluate((el) => el.currentTime < 175.75))
    await click('还原第 175 段')
    assert.equal(await draft.inputValue(), '验收 A 验收 B')
    assert.equal(await end.inputValue(), '175900')
    await draft.fill('未保存内容')
    await seek(175.2)
    page.once('dialog', (dialog) => dialog.dismiss())
    await click('退出登录')
    assert.equal(await draft.inputValue(), '未保存内容')
    await click('加载更早段落')
    const previous = page.getByLabel('段落 4', { exact: true })
    await previous.fill('临时修改')
    await click('还原第 4 段')
    assert.equal(await previous.inputValue(), '讨论内容')
    await page.getByLabel('段落 5', { exact: true }).fill('前页修改')
    assert.equal(await draft.inputValue(), '未保存内容')
    await click('保存修改')
    await page.locator('.matched[data-seq="5"]').getByText('前页修改').waitFor()
    assert.equal(signed, 1)
    assert.ok(
      Math.abs((await audio.evaluate((el) => el.currentTime)) - 175.2) < 0.2,
    )
    await click('导出')
    await click('生成文件')
    await click('重试查询')
    await page.getByText('下载文件').waitFor()
    assert.equal(exports, 1)
    assert.equal(polls, 2)
    assert.deepEqual(
      changes.map((c) => c.text),
      ['前页修改', '未保存内容'],
    )
    assert.ok(
      await page.evaluate(
        () =>
          document.documentElement.scrollWidth <=
          document.documentElement.clientWidth,
      ),
    )
    let permission = 'edit'
    let version = 2
    const shared = { ...rows[0], text: '共同校对' }
    await page.route(base + '/api/transcripts/shared**', (route) => {
      const req = route.request()
      const url = new URL(req.url())
      const path = url.pathname.slice('/api/transcripts/shared'.length)
      const conflict = () =>
        route.fulfill({ status: 409, json: { code: 'VERSION_CONFLICT' } })
      if (!path)
        return route.fulfill({
          json: {
            ...item,
            id: 'shared',
            audio_saved: true,
            status: 'done',
            duration_ms: 5000,
            my_permission: permission,
            current_version: version,
          },
        })
      if (path === '/segments') {
        if (req.method() === 'GET')
          return route.fulfill({
            json: { items: [shared], total: 1, page: 1, page_size: 100 },
          })
        if (permission === 'view')
          return route.fulfill({ status: 403, json: { code: 'FORBIDDEN' } })
        const batch = req.postDataJSON()
        assert.equal(batch.base_version, version)
        Object.assign(shared, batch.changes[0])
        return route.fulfill({ json: { version_no: ++version } })
      }
      if (path === '/versions')
        return route.fulfill({
          json: [{ version_no: 1, created_at: item.created_at, locked: false }],
        })
      if (path === '/versions/1')
        return route.fulfill({
          json: { snapshot: { segments: [shared], speakers: [] } },
        })
      if (path === '/versions/1/restore') {
        assert.equal(url.searchParams.get('base_version'), '4')
        version++
        return conflict()
      }
      return route.fulfill({ json: [] })
    })
    await page.route(base + '/api/transcripts/shared/audio**', (route) =>
      route.fulfill({ status: 410, json: { code: 'FILE_EXPIRED' } }),
    )
    await page.goto(base + '/transcripts/shared')
    await page.getByText(/播放音频已过期/).waitFor()
    assert.equal(await page.getByText('重新获取音频').count(), 0)
    await click('编辑段落')
    const line = page.getByLabel('段落 1', { exact: true })
    assert.equal(
      await page.getByRole('button', { name: '回听第 1 段' }).count(),
      0,
    )
    await line.fill('我的正文')
    await page.locator('#edit-line-1 input[type=number]').last().fill('1950')
    permission = 'view'
    await click('保存修改')
    await page.getByText(/草稿已保留/).waitFor()
    assert.equal(await line.inputValue(), '我的正文')
    assert.ok(await line.isDisabled())
    await click('加载最新稿')
    await page.getByText(/当前为只读权限/).waitFor()
    permission = 'edit'
    version++
    shared.text = '同事的正文'
    await click('加载最新稿')
    await page.getByText('冲突字段：正文').waitFor()
    await click('采用最新稿')
    await click('保存修改')
    await page.locator('.segment-list').getByText('同事的正文').waitFor()
    assert.equal(shared.end_ms, 1950)
    await click('版本历史')
    await click('恢复版本 1')
    await click('确认恢复')
    await page.getByText(/本次操作未执行/).waitFor()
    await click('加载最新稿')
    await page
      .locator('.edit-tools')
      .getByText('版本 5', { exact: true })
      .waitFor()
    let reads = 0,
      submissions = 0
    await page.route(base + '/api/summary-templates', (route) =>
      route.fulfill({ json: [{ id: 't', name: '会议纪要' }] }),
    )
    await page.route(base + '/api/transcripts/shared/summaries', (route) => {
      if (route.request().method() === 'POST') {
        submissions++
        return route.fulfill({ json: { job_id: 'existing' } })
      }
      if (++reads === 2) return route.abort('failed')
      return route.fulfill({
        json: [
          {
            id: 'summary',
            template_id: 't',
            status: reads === 1 ? 'queued' : 'done',
            content_md: '回归纪要',
            source_version: 4,
          },
        ],
      })
    })
    await page.reload()
    await page.getByText('会议摘要', { exact: true }).click()
    await page.getByText('摘要排队中…').waitFor()
    await click('重试查询')
    await page.getByText('摘要基于版本 4，当前稿件为版本 5。').waitFor()
    assert.equal(submissions, 0)
    await page.route(base + '/api/admin/audit-logs**', (route) => {
      const failed =
        new URL(route.request().url()).searchParams.get('action') ===
        'job.failed'
      const items = failed
        ? [
            {
              id: 1,
              action: 'job.failed',
              target_type: 'job',
              target_id: 'sample',
              created_at: item.created_at,
              detail: { type: 'summarize', error: 'ENGINE_UNAVAILABLE' },
            },
          ]
        : []
      return route.fulfill({ json: { items, total: items.length } })
    })
    await page.route(base + '/api/admin/users**', (route) =>
      route.fulfill({ json: { items: [], total: 0 } }),
    )
    await page.goto(base + '/admin')
    await page.getByText('审计日志', { exact: true }).click()
    await click('失败任务')
    await page.getByText('summarize · ENGINE_UNAVAILABLE').waitFor()
    await click('失败任务')
    await page.getByText('没有匹配的日志').waitFor()
    const archive = {
      ...item,
      id: 'archive',
      title: '验收会议',
      folder_id: 'root',
      status: 'done',
      current_version: 1,
    }
    let moved = false
    await page.route(base + '/api/folders', (route) =>
      route.fulfill({
        json: [
          {
            id: 'root',
            name: '产品部',
            children: [{ id: 'child', name: '归档', children: [] }],
          },
        ],
      }),
    )
    await page.route(base + '/api/tags', (route) =>
      route.fulfill({
        json: [{ id: 'review', name: '复核', color: '#117b65' }],
      }),
    )
    let holdPoll = false,
      releasePoll
    const delayedPoll = new Promise((resolve) => {
      releasePoll = resolve
    })
    await page.route(base + '/api/transcripts?**', async (route) => {
      if (holdPoll) await delayedPoll
      const params = new URL(route.request().url()).searchParams
      const number = Number(params.get('page'))
      const filtered =
        params.get('q') === '验收' &&
        params.get('folder_id') === 'root' &&
        params.get('recursive') === 'false' &&
        params.get('tag') === 'review' &&
        params.get('sort') === 'duration'
      const entries = filtered
        ? number === 2
          ? moved
            ? []
            : [{ ...archive, match_seq: 5 }]
          : Array.from({ length: 20 }, (_, i) => ({
              ...archive,
              title: '验收记录' + (i + 1),
              id: 'r' + i,
            }))
        : [item]
      return route.fulfill({
        json: {
          page: number,
          page_size: 20,
          total: filtered ? (moved ? 20 : 21) : 1,
          items: entries,
        },
      })
    })
    await page.route(base + '/api/transcripts/archive**', (route) => {
      const req = route.request()
      if (req.method() === 'PATCH') {
        assert.deepEqual(req.postDataJSON(), { folder_id: 'child' })
        moved = true
      }
      const path = new URL(req.url()).pathname
      const json = path.endsWith('/archive')
        ? archive
        : path.endsWith('/segments')
          ? {
              items: [{ ...shared, seq: 5, text: '会后验收' }],
              total: 1,
              page: 1,
              page_size: 100,
            }
          : path.endsWith('/matches')
            ? [{ seq: 5, count: 1 }]
            : []
      return route.fulfill({ json })
    })
    await page.goto(base)
    await page.getByText('产品部', { exact: true }).click()
    await page.getByText('包含子文件夹').click()
    await click('复核')
    await page.getByLabel('排序方式').selectOption('duration')
    const search = page.getByLabel('搜索转写')
    await search.fill('验收')
    await click('搜索')
    await page.locator('.n-pagination').getByText('2', { exact: true }).click()
    await page.getByText('验收会议', { exact: true }).click()
    await page.locator('[data-seq="5"] mark.current').waitFor()
    await page.getByRole('link', { name: /返回工作台/ }).click()
    await page.getByText('验收会议', { exact: true }).waitFor()
    assert.equal(await search.inputValue(), '验收')
    assert.equal(await page.getByLabel('排序方式').inputValue(), 'duration')
    assert.equal(
      await page
        .getByRole('button', { name: '复核', exact: true })
        .getAttribute('aria-pressed'),
      'true',
    )
    holdPoll = true
    await search.fill('尚未提交')
    const poll = await page.waitForRequest(
      (r) => r.url().includes('/api/transcripts?'),
      { timeout: 9000 },
    )
    assert.equal(new URL(poll.url()).searchParams.get('q'), '验收')
    assert.ok(
      await page.getByRole('button', { name: '搜索', exact: true }).isEnabled(),
    )
    holdPoll = false
    releasePoll()
    await click('移动转写')
    await page.getByLabel('目标文件夹').selectOption('child')
    await click('移动')
    await page.getByText('验收记录1', { exact: true }).waitFor()
    assert.ok(moved)
    assert.ok(
      await page.evaluate(
        () =>
          document.documentElement.scrollWidth <=
          document.documentElement.clientWidth,
      ),
    )
    await click('重置筛选')
    await page.getByText(item.title, { exact: true }).waitFor()
    assert.equal(await search.inputValue(), '')
    assert.deepEqual(errors, [])
    await page.close()
  }
} finally {
  await browser.close()
}
