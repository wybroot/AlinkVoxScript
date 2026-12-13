/* global localStorage, performance, URL */
import assert from 'node:assert/strict'
import process from 'node:process'
const { chromium } = await import(
  process.env.PLAYWRIGHT_MODULE || '/pw/node_modules/playwright-core/index.mjs'
)
const browser = await chromium.launch({
  args: [
    '--no-sandbox',
    ...(process.env.TEST_TLS_PIN
      ? ['--ignore-certificate-errors-spki-list=' + process.env.TEST_TLS_PIN]
      : []),
  ],
  executablePath:
    process.env.CHROMIUM_PATH ||
    '/ms-playwright/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell',
})
const base = process.env.BASE_URL || 'http://localhost:5180'
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(6000)
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('Network.emulateNetworkConditions', {
    offline: false,
    latency: 20,
    downloadThroughput: 6250000,
    uploadThroughput: 6250000,
  })
  for (const cold of [true, false]) {
    await page.goto(base + '/login')
    await page.waitForSelector('input')
    await page.waitForFunction(
      () => performance.getEntriesByName('first-contentful-paint').length,
    )
    const stats = await page.evaluate(() => {
      const resources = performance
        .getEntriesByType('resource')
        .filter((e) => !e.name.includes('favicon'))
      return {
        requests: resources.length,
        bytes: resources.reduce((sum, r) => sum + r.transferSize, 0),
        fcp: Math.round(
          performance.getEntriesByName('first-contentful-paint')[0].startTime,
        ),
      }
    })
    process.stdout.write(JSON.stringify(stats) + '\n')
    assert.ok(stats.requests > 0 && stats.requests <= 10)
    assert.ok(
      cold ? stats.bytes > 0 && stats.bytes < 350000 : stats.bytes === 0,
    )
  }
  await page.evaluate(() =>
    localStorage.setItem(
      'auth',
      JSON.stringify({
        access_token: 'test',
        refresh_token: 'test',
        user: { id: 'me', role: 'admin' },
      }),
    ),
  )
  // Hold the defaults response until the other two requests reach the proxy.
  let release
  const gate = new Promise((resolve) => {
    release = resolve
  })
  const pending = new Set(['/api/folders', '/api/live-sessions/engines'])
  let live = false
  await page.route(base + '/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname
    if (live) {
      pending.delete(path)
      if (!pending.size) release()
      if (path.endsWith('/defaults')) await gate
    }
    return route.fulfill({
      json: path.endsWith('/transcripts')
        ? { items: [], total: 0, page: 1, page_size: 20 }
        : path.endsWith('/defaults')
          ? { save_audio: false }
          : [],
    })
  })
  await page.goto(base + '/')
  const button = page.getByRole('button', { name: '实时转写', exact: true })
  await button.waitFor()
  live = true
  const start = Date.now()
  await button.click()
  await page.getByLabel('会话标题', { exact: true }).waitFor()
  assert.equal(pending.size, 0)
  process.stdout.write(
    'workbench to live (mock): ' + (Date.now() - start) + 'ms\n',
  )
} finally {
  await browser.close()
}
