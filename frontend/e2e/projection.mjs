/* global document,localStorage */
import assert from 'node:assert/strict'
import process from 'node:process'
const { chromium } = await import(
  process.env.PLAYWRIGHT_MODULE || '/pw/node_modules/playwright-core/index.mjs'
)
const browser = await chromium.launch({
  executablePath:
    process.env.CHROMIUM_PATH ||
    '/ms-playwright/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell',
  args: ['--no-sandbox'],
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
    await page.route(base + '/api/**', (route) => {
      const url = route.request().url()
      const json = url.includes('/segments')
        ? {
            segments: Array.from({ length: 12 }, (_, i) => caption(i + 1)),
            has_more: false,
          }
        : url.endsWith('/folders')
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
    if (width === 1920) {
      await page.goto(base + '/live/new')
      await page.getByLabel('会话标题', { exact: true }).fill(item.title)
      await page.getByLabel('网络音频源').click()
      await page.getByText('开始转写').click()
      await page.getByText('网络流重连中').waitFor()
      assert.equal(await page.getByText('重新接入麦克风').count(), 0)
    }
    assert.deepEqual(errors, [])
    await page.close()
  }
} finally {
  await browser.close()
}
