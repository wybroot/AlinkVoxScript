/* global document,window */
import assert from 'node:assert/strict'
import console from 'node:console'
import fs from 'node:fs'
import process from 'node:process'
const { chromium } = await import(
  process.env.PLAYWRIGHT_MODULE || '/pw/node_modules/playwright-core/index.mjs'
)
const out = process.env.EVIDENCE_DIR || '/evidence'
const { tid, accounts } = JSON.parse(fs.readFileSync(out + '/qa38.json'))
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
  const text = page.locator('.segment-list li').first()
  const version = page.locator('.edit-tools .muted').filter({ hasText: '版本' })
  const before = Number((await version.innerText()).match(/\d+/)[0])
  const original = await text.innerText()
  const edit = '版本验收修改' + before
  await button('编辑段落').click()
  const first = page.getByLabel(/^段落 \d+$/).first()
  const previous = await first.inputValue()
  await first.fill(edit)
  await page.getByLabel('说话人').first().fill('小林')
  await button('保存修改').click()
  await text.filter({ hasText: edit }).waitFor()
  for (const [label, fmt] of [
    ['Markdown', 'md'],
    ['TXT', 'txt'],
    ['Word', 'docx'],
    ['PDF', 'pdf'],
  ]) {
    await button('导出').click()
    await page.getByLabel(label, { exact: true }).check()
    await button('生成文件').click()
    const link = page.getByText('下载文件', { exact: true })
    await link.waitFor({ timeout: 30000 })
    const downloaded = page.waitForEvent('download')
    await link.click()
    const file = await downloaded
    assert.match(file.suggestedFilename(), /^产品例会_\d{8}\./)
    assert.ok(file.suggestedFilename().endsWith('.' + fmt))
    const path = out + '/sample.' + fmt
    await file.saveAs(path)
    const data = fs.readFileSync(path)
    if (fmt === 'pdf') assert.equal(data.toString('ascii', 0, 5), '%PDF-')
    else if (fmt === 'docx') assert.equal(data.toString('ascii', 0, 2), 'PK')
    else assert.ok(data.toString().includes('[00:00:00] 小林：' + edit))
    console.log(fmt, data.length)
  }
  await button('版本历史').click()
  await page
    .getByRole('button', { name: new RegExp(`^版本 ${before} `) })
    .click()
  const preview = page.getByLabel('版本预览')
  await preview.waitFor()
  assert.ok((await preview.innerText()).includes(previous))
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 850 })
    assert.ok(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    )
    await page.screenshot({
      path: `${out}/versions-${width}.png`,
      animations: 'disabled',
    })
  }
  await button('恢复版本 ' + before).click()
  await button('确认恢复').click()
  await version.filter({ hasText: `版本 ${before + 2}` }).waitFor()
  await text.filter({ hasText: previous }).waitFor()
  assert.equal(await text.innerText(), original)
  await button('版本历史').click()
  await button('锁定').click()
  await version.filter({ hasText: '已锁定' }).waitFor()
  assert.ok(await button('编辑段落').isDisabled())
  await button('版本历史').click()
  await button('解锁').click()
  await page
    .locator('.edit-tools button:enabled')
    .filter({ hasText: '编辑段落' })
    .waitFor()
  await page.getByText('会议摘要', { exact: true }).click()
  await page.getByText('暂无摘要').waitFor()
  assert.deepEqual(errors, [])
  console.log('preview, restore, lock, unlock and summary passed')
} catch (error) {
  await page.screenshot({ path: out + '/failure.png' })
  console.log(errors)
  throw error
} finally {
  await browser.close()
}
