/* global document,window */
import assert from 'node:assert/strict'
import console from 'node:console'
import fs from 'node:fs'
import process from 'node:process'
const { chromium } = await import(
  process.env.PLAYWRIGHT_MODULE || '/pw/node_modules/playwright-core/index.mjs'
)
const out = process.env.EVIDENCE_DIR || '/evidence'
const { tid, accounts } = JSON.parse(fs.readFileSync(out + '/qa43.json'))
const browser = await chromium.launch({
  env: { ...process.env, LANG: 'C.UTF-8' },
  executablePath:
    process.env.CHROMIUM_PATH ||
    '/ms-playwright/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell',
  args: ['--no-sandbox'],
})
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
const button = (name) => page.getByRole('button', { name, exact: true })
const errors = []
page.on('pageerror', (e) => errors.push(e.message))
page.setDefaultTimeout(10000)
try {
  const base = process.env.BASE_URL || 'http://localhost:5180'
  await page.goto(base + '/transcripts/' + tid)
  await page.getByLabel('用户名').fill(accounts[0].username)
  await page.getByLabel('密码', { exact: true }).fill(accounts[0].password)
  await button('登录').click()
  const names = page.locator('.segment-list .speaker')
  await names.first().waitFor()
  const initial = await names.first().innerText()
  const target = initial === '周敏' ? '林晓' : '周敏'
  const marker = target === '周敏' ? '#ad327e' : '#075394'
  await button('说话人').click()
  await page.getByLabel('显示名称', { exact: true }).fill(target)
  await page.getByLabel('标记颜色', { exact: true }).fill(marker)
  await page.screenshot({ path: out + '/edit.png', animations: 'disabled' })
  await button('保存说话人').click()
  await names.first().filter({ hasText: target }).waitFor()
  await page.reload()
  await names.first().waitFor()
  assert.deepEqual(await names.allInnerTexts(), [target, 'speaker_2', target])
  assert.equal(
    await names.last().evaluate((el) => el.style.getPropertyValue('--marker')),
    marker,
  )
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 900 })
    assert.ok(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    )
    await page.screenshot({
      path: out + '/speakers-' + width + '.png',
      fullPage: true,
    })
  }
  assert.deepEqual(errors, [])
  console.log('rename, color, refresh and layout passed')
} catch (error) {
  await page.screenshot({ path: out + '/failure.png' })
  throw error
} finally {
  await browser.close()
}
