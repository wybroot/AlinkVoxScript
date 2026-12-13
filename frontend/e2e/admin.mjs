/* global document,window */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import process from 'node:process'
const { chromium } = await import(
  process.env.PLAYWRIGHT_MODULE || '/pw/node_modules/playwright-core/index.mjs'
)
const out = process.env.EVIDENCE_DIR || '/evidence'
const { username, password } = JSON.parse(fs.readFileSync(out + '/qa49.json'))
const browser = await chromium.launch({
  env: { ...process.env, LANG: 'C.UTF-8' },
  executablePath:
    process.env.CHROMIUM_PATH ||
    '/ms-playwright/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell',
  args: ['--no-sandbox'],
})
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
const button = (name) => page.getByRole('button', { name, exact: true })
const tab = (name) => page.getByText(name, { exact: true }).first().click()
const snap = async (name) => {
  await page.waitForFunction(() => {
    const pane = document.querySelector('.admin-pane')
    if (!pane) return false
    const bottom = pane.getBoundingClientRect().bottom
    for (let el = pane.parentElement; el; el = el.parentElement) {
      if (
        window.getComputedStyle(el).overflowY === 'hidden' &&
        el.getBoundingClientRect().bottom + 1 < bottom
      )
        return false
    }
    return true
  })
  await page.screenshot({
    path: `${out}/${name}.png`,
    animations: 'disabled',
    fullPage: true,
  })
  assert(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  )
}
const errors = []
page.on('pageerror', (e) => errors.push(e.message))
page.setDefaultTimeout(7000)
try {
  await page.goto((process.env.BASE_URL || 'http://localhost:5180') + '/admin')
  await page.getByLabel('用户名').fill(username)
  await page.getByLabel('密码', { exact: true }).fill(password)
  await button('登录').click()
  await tab('用户管理')
  await page.getByLabel('搜索用户').fill(username)
  await button('查询').click()
  const row = page.locator('.admin-row').filter({ hasText: username + '_u' })
  await page
    .locator('.admin-row')
    .filter({ hasText: username })
    .first()
    .waitFor()
  const close = async () => {
    await page.locator('code').waitFor()
    await page.keyboard.press('Escape')
    await page.locator('code').waitFor({ state: 'hidden' })
  }
  if (!(await row.count())) {
    await button('新增用户').click()
    await page.getByLabel('用户名', { exact: true }).fill(username + '_u')
    await page.getByLabel('显示名称').fill('设计组')
    await button('保存').click()
    await close()
  }
  await row.getByText('重置密码').click()
  await page.locator('.n-popconfirm__action button').last().click()
  await close()
  await snap('users')
  await tab('用量统计')
  await page.getByLabel('汇总维度').selectOption('engine')
  await button('查询').click()
  await page
    .getByText(/暂无用量记录|文件 \d+/)
    .first()
    .waitFor()
  await snap('usage')
  await tab('审计日志')
  await page.getByLabel('操作人').fill(username)
  await button('查询').click()
  await page
    .getByText('admin.user.reset_password', { exact: true })
    .first()
    .click()
  await snap('audit')
  await tab('存储用量')
  await page.getByText(/存储分布/).waitFor()
  await snap('storage')
  await tab('系统设置')
  await page.getByLabel(/上传上限/).waitFor()
  await snap('settings')
  await page.setViewportSize({ width: 375, height: 812 })
  await snap('mobile')
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
