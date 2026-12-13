/* global document,localStorage,URL */
import assert from 'node:assert/strict'
import process from 'node:process'
const { chromium } = await import(
  process.env.PLAYWRIGHT_MODULE || '/pw/node_modules/playwright-core/index.mjs'
)
const browser = await chromium.launch({
  executablePath:
    process.env.CHROMIUM_PATH ||
    '/ms-playwright/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell',
  args: [
    '--no-sandbox',
    '--use-fake-device-for-media-stream',
    '--use-fake-ui-for-media-stream',
  ],
})
const base = process.env.BASE_URL || 'http://localhost:5180'
const sid = 'd4d8b180-d497-4f2c-adb2-957325e00fbd'
try {
  for (const [width, height] of [
    [1920, 1080],
    [390, 844],
    [320, 568],
  ]) {
    const page = await browser.newPage({ viewport: { width, height } })
    page.setDefaultTimeout(9000)
    const errors = []
    page.on('pageerror', (e) => errors.push(e.message))
    await page.addInitScript(() =>
      localStorage.setItem(
        'auth',
        JSON.stringify({
          access_token: 'test',
          refresh_token: 'test',
          user: { id: 'host', role: 'admin', display_name: '主持人' },
        }),
      ),
    )
    const caption = (seq) => ({
      seq,
      start_ms: seq * 5000,
      end_ms: seq * 5000 + 4700,
      text: [
        '先看一下本次展览的路线安排。',
        '从东门进入，沿着河岸向北走，第一站是城市记忆展厅。',
        '下一场讲解将在下午两点开始。',
      ][seq % 3],
    })
    const item = {
      id: sid,
      host_id: 'host',
      title: '城市记忆 · 策展会议',
      status: 'live',
      language: 'zh',
      source_type: 'stream',
      stream_status: 'reconnecting',
      received_ms: 5000,
    }
    let initialFailure = width === 1920,
      count = 12,
      rotations = 0,
      stops = 0,
      failTail = false
    await page.route(base + '/api/**', (route) => {
      const url = route.request().url()
      if (url.endsWith('/' + sid) && initialFailure) {
        initialFailure = false
        return route.abort('failed')
      }
      if (url.includes('/segments') && failTail) {
        failTail = false
        return route.abort('failed')
      }
      if (url.includes('/rotate-capture-token')) {
        rotations++
        return route.fulfill({ json: { capture_token: 'test-browser-token' } })
      }
      if (url.endsWith('/stop')) {
        stops++
        item.status = 'ended'
        return route.fulfill({ json: { status: 'ending' } })
      }
      if (url.includes('/transcripts/archive')) {
        return route.fulfill({
          json: url.endsWith('/archive')
            ? {
                id: 'archive',
                status: 'done',
                title: item.title,
                source_type: 'live',
                speakers: [],
                tags: [],
                my_permission: 'owner',
                current_version: 1,
              }
            : url.includes('/segments')
              ? { items: [], total: 0, page: 1, page_size: 100 }
              : [],
        })
      }
      if (url.endsWith('/start?source_type=agent')) {
        item.source_type = 'agent'
        item.capture_connected = false
        item.received_ms = 0
        return route.fulfill({ json: { capture_token: 'test-agent-token' } })
      }
      if (url.includes('/segments')) {
        const params = new URL(url).searchParams
        const since = Number(params.get('since_seq'))
        const limit = Number(params.get('limit'))
        return route.fulfill({
          json: {
            segments: Array.from(
              { length: Math.min(limit, count - since) },
              (_, i) => caption(since + i + 1),
            ),
            has_more: since + limit < count,
          },
        })
      }
      const json = url.endsWith('/folders')
        ? []
        : url.endsWith('/engines')
          ? [{ id: 'example', provider: 'funasr', name: '现场识别' }]
          : url.endsWith('/defaults')
            ? { save_audio: false }
            : url.endsWith('/live-sessions')
              ? { ...item, status: 'idle' }
              : item
      return route.fulfill({ json })
    })
    let ws
    await page.routeWebSocket('**/ws/live/**', (socket) => {
      ws = socket
      socket.send(JSON.stringify({ type: 'session_state', status: 'live' }))
    })
    await page.goto(base + '/live/' + sid + '/view')
    await page.getByText('直播中', { exact: true }).waitFor()
    await page.getByLabel('大屏模式').click()
    await page.locator('.projection').waitFor()
    const reader = page.locator('.reader')
    assert.equal(
      await reader.evaluate((el) => el.style.fontSize),
      width === 1920 ? '56px' : '32px',
    )
    for (let i = 13; i <= 60; i++)
      ws.send(JSON.stringify({ ...caption(i), type: 'seg_final' }))
    await page.locator('[data-seq="60"]').waitFor()
    await page.waitForFunction(() => {
      const el = document.querySelector('.reader')
      return el.scrollHeight - el.scrollTop - el.clientHeight < 2
    })
    assert.ok(
      await reader.evaluate(
        (el) => el.scrollWidth <= el.clientWidth && el.clientHeight > 200,
      ),
    )
    assert.ok(
      await page.evaluate(
        () =>
          document.querySelector('.viewer').scrollWidth <=
          document.documentElement.clientWidth,
      ),
    )
    await page.screenshot({
      path:
        (process.env.EVIDENCE_DIR || '/evidence') +
        '/projection-' +
        width +
        '.png',
    })
    await page.getByLabel('退出大屏').click()
    assert.equal(await reader.evaluate((el) => el.style.fontSize), '26px')
    count = 63
    ws.send(JSON.stringify({ ...caption(63), type: 'seg_final' }))
    await page.locator('[data-seq="61"]').waitFor()
    assert.equal(await page.locator('[data-seq]').count(), 63)
    const before = ws
    count = 64
    await ws.close({ code: 1013 })
    await page.locator('[data-seq="64"]').waitFor()
    await page.getByText('直播中', { exact: true }).waitFor()
    assert.notEqual(ws, before)
    await page.getByText('暂停跟随').click()
    count = 765
    ws.send(
      JSON.stringify({
        type: 'backlog',
        segments: Array.from({ length: 701 }, (_, i) => caption(65 + i)),
      }),
    )
    await page.getByText('回到最新 · 701').waitFor()
    assert.equal(await page.locator('[data-seq="1"]').count(), 1)
    await page.getByText('回到最新 · 701').click()
    await page.locator('[data-seq="765"]').waitFor()
    assert.equal(await page.locator('[data-seq]').count(), 500)
    await page.getByText('更早的字幕').click()
    await page.locator('[data-seq="66"]').waitFor()
    await page.getByText('后续字幕').click()
    await page.locator('[data-seq="266"]').waitFor()
    await page.getByText('回到最新').click()
    item.status = 'ended'
    count = 766
    failTail = width === 1920
    ws.send(JSON.stringify({ type: 'session_ended' }))
    await page.locator('[data-seq="766"]').waitFor()
    await page.getByText('已结束', { exact: true }).waitFor()
    item.status = 'live'
    count = 12
    if (width === 1920) {
      await page.goto(base + '/live/new')
      await page.getByLabel('会话标题', { exact: true }).fill(item.title)
      await page.getByLabel('网络音频源').click()
      await page.getByText('开始转写').click()
      await page.getByText('网络流重连中').waitFor()
      assert.equal(await page.getByText('重新接入麦克风').count(), 0)
      await page.goto(base + '/live/new')
      await page.getByLabel('会话标题', { exact: true }).fill(item.title)
      await page.getByText('系统默认麦克风', { exact: true }).click()
      await page.getByText('本地采集 Agent', { exact: true }).click()
      await page.getByText('开始转写').click()
      await page.getByText('等待 Agent 接入').waitFor()
      assert.equal(
        await page.getByLabel('采集令牌', { exact: true }).inputValue(),
        'test-agent-token',
      )
      item.capture_connected = true
      await page.getByText('Agent 已连接').waitFor()
      assert.equal(
        await page.getByLabel('采集令牌', { exact: true }).count(),
        0,
      )
      assert.equal(await page.getByText('重新接入麦克风').count(), 0)
    }
    item.source_type = 'browser'
    item.capture_connected = true
    item.received_ms = 125000
    item.transcript_id = 'archive'
    initialFailure = true
    let captures = 0
    await page.routeWebSocket('**/ws/capture/**', (socket) => {
      captures++
      socket.onMessage((message) => {
        if (typeof message === 'string' && JSON.parse(message).type === 'stop')
          void socket.close({ code: 1011 })
        if (typeof message !== 'string' && captures === 1)
          void socket.close({ code: 1013 })
      })
      socket.send(JSON.stringify({ type: 'state', status: 'live' }))
    })
    await page.goto(base + '/live/' + sid)
    const click = (name) =>
      page.getByRole('button', { name, exact: true }).click()
    await click('重新加载主持台')
    await click('接管麦克风')
    await click('取消')
    assert.equal(rotations, 0)
    await click('接管麦克风')
    await click('确认接管')
    await page
      .locator('.transport time')
      .getByText(/02:0[7-9]/)
      .waitFor()
    await page.getByText('采集中', { exact: true }).waitFor()
    assert.equal(captures, 2)
    assert.equal(rotations, 1)
    await click('结束会话')
    await page.waitForURL(base + '/transcripts/archive')
    assert.equal(stops, 1)
    item.status = 'failed'
    await page.goto(base + '/live/' + sid)
    assert.equal(
      await page
        .getByRole('link', { name: '查看已保存文字稿' })
        .getAttribute('href'),
      '/transcripts/archive',
    )
    assert.deepEqual(errors, [])
    await page.close()
  }
} finally {
  await browser.close()
}
