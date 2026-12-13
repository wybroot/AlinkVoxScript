/* global document, Event, window */
import fs from 'node:fs'
import console from 'node:console'
import process from 'node:process'
import assert from 'node:assert/strict'
const { chromium } = await import(
  process.env.PLAYWRIGHT_MODULE || '/pw/node_modules/playwright-core/index.mjs'
)
const evidence = process.env.EVIDENCE_DIR || '/evidence'
const [, account] = JSON.parse(fs.readFileSync(evidence + '/credentials.json'))
const url =
  fs
    .readFileSync(evidence + '/session.txt', 'utf8')
    .replace(
      'http://localhost:5180',
      process.env.BASE_URL || 'http://localhost:5180',
    ) + '/view'
const browser = await chromium.launch({
  executablePath:
    process.env.CHROMIUM_PATH ||
    '/ms-playwright/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell',
  args: ['--no-sandbox'],
})
const context = await browser.newContext({
  viewport: { width: 390, height: 844 },
  hasTouch: true,
  isMobile: true,
})
const page = await context.newPage()
const errors = []
page.on('pageerror', (e) => errors.push(e.message))
const seq = () =>
  page
    .locator('[data-seq]')
    .last()
    .evaluate((el) => Number(el.dataset.seq))
try {
  await page.goto(url)
  await page.getByLabel('用户名').fill(account.username)
  await page.getByLabel('密码', { exact: true }).fill(account.password)
  await page.getByRole('button', { name: '登录' }).click()
  await page.waitForURL(url)
  await page.getByText('直播中', { exact: true }).waitFor({ timeout: 10000 })
  await page.locator('[data-seq]').first().waitFor()
  for (const [width, height] of [
    [320, 568],
    [375, 667],
    [390, 844],
    [768, 1024],
    [1024, 768],
    [1366, 1024],
  ]) {
    await page.setViewportSize({ width, height })
    await page.waitForTimeout(150)
    assert.ok(
      await page.evaluate(
        () =>
          document.documentElement.scrollWidth <= window.innerWidth &&
          [...document.querySelectorAll('footer button')].every(
            (b) => b.offsetWidth >= 44 && b.offsetHeight >= 44,
          ),
      ),
    )
    if ([320, 390, 1024].includes(width))
      await page.screenshot({ path: evidence + '/viewer-' + width + '.png' })
  }
  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByRole('button', { name: '增大字号' }).click()
  assert.equal(
    await page.locator('.reader').evaluate((el) => el.style.fontSize),
    '28px',
  )
  await page.waitForFunction(
    () => {
      const el = document.querySelector('.reader')
      return el.scrollHeight - el.clientHeight > 50
    },
    null,
    { timeout: 60000 },
  )
  await page.getByRole('button', { name: '暂停跟随' }).click()
  const reader = page.locator('.reader')
  await reader.evaluate((el) => (el.scrollTop = 50))
  const before = await seq()
  await page.waitForFunction(
    (n) =>
      Number([...document.querySelectorAll('[data-seq]')].at(-1).dataset.seq) >
      n,
    before,
    { timeout: 16000 },
  )
  assert.equal(await reader.evaluate((el) => el.scrollTop), 50)
  await page.getByRole('button', { name: /回到最新/ }).click()
  await page.waitForFunction(() => {
    const el = document.querySelector('.reader')
    return el.scrollHeight - el.scrollTop - el.clientHeight < 3
  })
  console.log('layout, login redirect, pause, resume passed', await seq())
  const pre = await seq()
  await context.setOffline(true)
  await page.waitForTimeout(10000)
  await context.setOffline(false)
  await page.waitForFunction(
    (n) =>
      Number([...document.querySelectorAll('[data-seq]')].at(-1).dataset.seq) >
      n,
    pre,
  )
  assert.ok(
    await reader.evaluate((el) =>
      [...el.querySelectorAll('[data-seq]')].every(
        (r, i) => Number(r.dataset.seq) === i + 1,
      ),
    ),
  )
  console.log('reconnected', await seq())
  const start = await seq()
  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', {
      configurable: true,
      value: true,
    })
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await context.setOffline(true)
  await page.waitForTimeout(30000)
  await context.setOffline(false)
  const synced = page.waitForResponse(
    (r) => r.url().includes('/segments?') && r.ok(),
  )
  await page.evaluate(() => {
    Reflect.deleteProperty(document, 'hidden')
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await synced
  await page.getByText('直播中', { exact: true }).waitFor({ timeout: 10000 })
  assert.ok((await seq()) > start)
  assert.ok(
    await reader.evaluate((el) =>
      [...el.querySelectorAll('[data-seq]')].every(
        (r, i) => Number(r.dataset.seq) === i + 1,
      ),
    ),
  )
  console.log('visibility recovery', await seq())
  await page.addInitScript(() => {
    window.WebSocket = class {
      constructor() {
        throw new Error('blocked')
      }
    }
  })
  await page.reload()
  await page.getByText('定时刷新', { exact: true }).waitFor()
  const prev = await seq()
  await page.waitForFunction(
    (n) =>
      Number([...document.querySelectorAll('[data-seq]')].at(-1).dataset.seq) >
      n,
    prev,
    { timeout: 16000 },
  )
  console.log('poll fallback', await seq())
  assert.deepEqual(errors, [])
} catch (e) {
  await page.screenshot({ path: evidence + '/viewer-failure.png' })
  console.log('errors', errors)
  throw e
} finally {
  await browser.close()
}
