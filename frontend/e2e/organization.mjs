/* global document,window */
import fs from 'node:fs'
import console from 'node:console'
import assert from 'node:assert/strict'
import process from 'node:process'
const { chromium } = await import(
  process.env.PLAYWRIGHT_MODULE || '/pw/node_modules/playwright-core/index.mjs'
)
const out = process.env.EVIDENCE_DIR || '/evidence'
const {
  accounts: [account],
} = JSON.parse(fs.readFileSync(out + '/qa36.json'))
const base = process.env.BASE_URL || 'http://localhost:5180'
const browser = await chromium.launch({
  executablePath:
    process.env.CHROMIUM_PATH ||
    '/ms-playwright/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell',
  args: ['--no-sandbox'],
})
const errors = []
const page = await browser.newPage()
page.on('pageerror', (e) => errors.push(e.message))
page.setDefaultTimeout(6500)
const button = (name) => page.getByRole('button', { name, exact: true })
const title = page.getByText('产品例会', { exact: true })
const prefix = String(Date.now()).slice(-5)
const parent = '项目' + prefix,
  child = '会议',
  tag = '待办' + prefix
try {
  await page.goto(base)
  await page.getByLabel('用户名').fill(account.username)
  await page.getByLabel('密码', { exact: true }).fill(account.password)
  await button('登录').click()
  for (const folder of [parent, child]) {
    await button('新建文件夹').click()
    await page.getByLabel('文件夹名称').fill(folder)
    await button('保存').click()
    await page.getByText(folder, { exact: true }).first().waitFor()
    await button('编辑文件夹').waitFor()
  }
  await button('全部转写').click()
  await button('移动转写').click()
  await page
    .getByLabel('目标文件夹')
    .selectOption({ label: parent + ' / ' + child })
  await button('移动').click()
  await page.getByLabel('目标文件夹').waitFor({ state: 'hidden' })
  await page.getByText(parent, { exact: true }).click()
  await title.click()
  await button('设置标签').click()
  await button('新建标签').click()
  await page.getByLabel('标签名称').fill(tag)
  await button('保存标签').click()
  await page.getByLabel(tag).waitFor()
  await button('应用标签').click()
  await page.getByRole('link', { name: /返回工作台/ }).click()
  await button(tag).click()
  await page.getByText(parent, { exact: true }).click()
  await page.getByLabel('排序方式').selectOption('duration')
  await page.getByLabel('搜索转写').fill('项目进展')
  const result = page.waitForResponse(
    (r) =>
      r.url().includes('api/transcripts?') &&
      r.url().includes('tag=') &&
      r.url().includes('folder_id=') &&
      r.url().includes('sort=duration') &&
      decodeURIComponent(r.url()).includes('项目进展'),
  )
  await button('搜索').click()
  assert.equal((await (await result).json()).total, 1)
  await title.waitFor()
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 900 })
    await page.waitForTimeout(250)
    await page.screenshot({
      path: out + '/org-' + width + '.png',
      fullPage: true,
    })
    assert.ok(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    )
  }
  assert.deepEqual(errors, [])
  console.log('nested move, tag, combined filter and two widths passed')
} catch (e) {
  await page.screenshot({ path: out + '/error.png' })
  console.log(errors)
  throw e
} finally {
  await browser.close()
}
