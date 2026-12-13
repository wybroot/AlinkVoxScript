/* global document, localStorage, URL */
import process from 'node:process'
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
    await page.route(base + '/api/**', (route) => {
      const req = route.request(),
        path = new URL(req.url()).pathname
      let json = []
      if (path.endsWith('/audio')) errors.push('unexpected playback request')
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
      if (path === '/api/transcripts/one') {
        if (req.method() === 'PATCH') item.title = req.postDataJSON().title
        if (req.method() === 'DELETE') deleted = true
        json = item
      }
      return route.fulfill({ json })
    })
    const click = (name) =>
      page.getByRole('button', { name, exact: true }).click()
    await page.goto(base)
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
    assert.deepEqual(errors, [])
    await page.close()
  }
} finally {
  await browser.close()
}
