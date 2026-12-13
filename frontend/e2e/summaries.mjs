/* global document,window */
import assert from 'node:assert/strict'
import console from 'node:console'
import fs from 'node:fs'
import process from 'node:process'
const { chromium } = await import(
  process.env.PLAYWRIGHT_MODULE || '/pw/node_modules/playwright-core/index.mjs'
)
const out = process.env.EVIDENCE_DIR || '/evidence'
const { tid, accounts } = JSON.parse(fs.readFileSync(out + '/qa46.json'))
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

  await page.getByText('管理后台', { exact: true }).click()
  const engine = '验收摘要' + tid.slice(0, 6)
  const template = '验收纪要' + tid.slice(0, 6)
  const row = (name) => page.locator('section').filter({ hasText: name })
  await page.locator('section').first().waitFor()
  if (!(await row(engine).count())) {
    await button('新增引擎').click()
    await page.getByLabel('名称').fill(engine)
    await page.locator('form select').selectOption('mock_llm')
    await button('保存').click()
    await row(engine).waitFor()
  }
  await row(engine).getByText('测试').click()
  await page.getByText(/连接成功/).waitFor()
  if (await row(engine).getByText('设为默认').count())
    await row(engine).getByText('设为默认').click()
  await row(engine).getByText('默认', { exact: true }).waitFor()
  await page.screenshot({ path: out + '/admin.png', animations: 'disabled' })
  await page.getByText('摘要模板', { exact: true }).first().click()
  await row('待办提取').waitFor()
  if (!(await row(template).count())) {
    await button('新增模板').click()
    await page.getByLabel('名称').fill(template)
    await page.getByLabel('提示词').fill('正文核对 {{title}}：{{transcript}}')
    await button('保存').click()
    await row(template).waitFor()
  }
  await page.goto(base + '/transcripts/' + tid)
  await page.locator('summary').click()
  await page.locator('.summary .n-select').first().click()
  await page.getByText(template, { exact: true }).last().click()
  await button('生成摘要').click()
  await page
    .locator('article')
    .filter({ hasText: '正文核对 产品例会' })
    .waitFor({ timeout: 25000 })
  await page.getByText(/mock_llm · 输入/).waitFor()
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 900 })
    assert.ok(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    )
    await page.screenshot({
      path: out + '/summary-' + width + '.png',
      fullPage: true,
    })
  }
  assert.deepEqual(errors, [])
  console.log('admin, test, default, template, generation and usage passed')
} catch (error) {
  await page.screenshot({ path: out + '/failure.png' })
  console.log(errors)
  throw error
} finally {
  await browser.close()
}
