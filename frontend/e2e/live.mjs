/* global document */
import fs from 'node:fs'
import console from 'node:console'
import process from 'node:process'
import assert from 'node:assert/strict'
const { chromium } = await import(
  process.env.PLAYWRIGHT_MODULE || '/pw/node_modules/playwright-core/index.mjs'
)
const base = process.env.BASE_URL || 'http://localhost:5180'
const evidence = process.env.EVIDENCE_DIR || '/evidence'
const [host] = JSON.parse(fs.readFileSync(evidence + '/credentials.json'))
const browser = await chromium.launch({
  executablePath:
    process.env.CHROMIUM_PATH ||
    '/ms-playwright/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell',
  args: [
    '--no-sandbox',
    '--use-fake-device-for-media-stream',
    '--use-fake-ui-for-media-stream',
    '--use-file-for-fake-audio-capture=' + evidence + '/mic.wav',
  ],
})
const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
const errors = []
page.on('pageerror', (e) => errors.push(e.message))
let finals = 0,
  previews = 0
page.on('websocket', (ws) =>
  ws.on('framereceived', ({ payload }) => {
    if (typeof payload === 'string' && payload.startsWith('{')) {
      const { type } = JSON.parse(payload)
      if (type === 'seg_final') finals++
      if (type === 'seg_partial') previews++
    }
  }),
)
try {
  await page.goto(base)
  await page.getByLabel('用户名').fill(host.username)
  await page.getByLabel('密码', { exact: true }).fill(host.password)
  await page.getByRole('button', { name: '登录' }).click()
  await page.getByRole('button', { name: '实时转写' }).click()
  await page.getByLabel('会话标题').fill('产品体验与设计评审')
  await page.getByText('中文', { exact: true }).click()
  await page.getByText('英语', { exact: true }).click()
  await page.locator('.settings .n-base-selection-label').last().click()
  await page.getByText('项目会议', { exact: true }).click()
  await page.screenshot({ path: evidence + '/create.png' })
  await page.getByRole('button', { name: '开始转写' }).click()
  await page.getByText('采集中', { exact: true }).waitFor({ timeout: 15000 })
  const started = Date.now()
  fs.writeFileSync(evidence + '/session.txt', page.url())
  console.log('connected')
  await page.locator('.host-lines time').first().waitFor({ timeout: 25000 })
  await page.screenshot({ path: evidence + '/studio.png' })
  const duration = Number(process.env.SECONDS_TO_RUN || 300)
  while (Date.now() - started < duration * 1000) {
    await page.waitForTimeout(
      Math.min(15000, duration * 1000 - (Date.now() - started)),
    )
    console.log(
      'seconds',
      Math.round((Date.now() - started) / 1000),
      'finals',
      finals,
      'previews',
      previews,
    )
  }
  await page.getByRole('button', { name: '结束会话' }).click()
  await page.waitForURL('**/transcripts/*', { timeout: 45000 })
  await page.locator('audio').waitFor()
  await page.locator('.segment-list button').first().click()
  await page.waitForFunction(
    () => document.querySelector('audio')?.currentTime > 0.5,
    null,
    { timeout: 10000 },
  )
  const seconds = await page.locator('audio').evaluate((el) => el.duration)
  assert.ok(Math.abs(seconds - duration) < 4)
  assert.ok(finals > 0 && previews > 0)
  assert.deepEqual(errors, [])
  console.log('replayed seconds', seconds, 'errors', errors.length)
  await page.screenshot({ path: evidence + '/replay.png' })
} catch (e) {
  await page.screenshot({ path: evidence + '/failure.png' })
  console.log('page errors', errors)
  throw e
} finally {
  await browser.close()
}
