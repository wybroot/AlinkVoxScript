/* global document,window */
import fs from 'node:fs'
import console from 'node:console'
import assert from 'node:assert/strict'
import process from 'node:process'
const { chromium } = await import(
  process.env.PLAYWRIGHT_MODULE || '/pw/node_modules/playwright-core/index.mjs'
)
const out = process.env.EVIDENCE_DIR || '/evidence'
const { tid, accounts } = JSON.parse(fs.readFileSync(out + '/qa33.json'))
const url =
  (process.env.BASE_URL || 'http://localhost:5180') + '/transcripts/' + tid
const browser = await chromium.launch({
  executablePath:
    process.env.CHROMIUM_PATH ||
    '/ms-playwright/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell',
  args: ['--no-sandbox'],
})
const errors = []
async function login(account, width) {
  const page = await browser.newPage({ viewport: { width, height: 900 } })
  page.on('pageerror', (e) => errors.push(e.message))
  page.setDefaultTimeout(6000)
  await page.goto(url)
  await page.getByLabel('用户名').fill(account.username)
  await page.getByLabel('密码', { exact: true }).fill(account.password)
  await page.getByRole('button', { name: '登录' }).click()
  await page.waitForURL(url)
  return page
}
const button = (page, name) => page.getByRole('button', { name, exact: true })
const put = async (page, code) => {
  const response = page.waitForResponse(
    (r) => r.request().method() === 'PUT' && r.url().endsWith('/segments'),
  )
  await button(page, '保存修改').click()
  assert.equal((await response).status(), code)
}
let a, b
try {
  a = await login(accounts[0], 1280)
  await button(a, '管理成员').click()
  await a.getByLabel('成员用户名').fill(accounts[1].username)
  await button(a, '添加').click()
  const permission = a.getByLabel(accounts[1].username + ' 的权限')
  await permission.waitFor()
  b = await login(accounts[1], 375)
  await b.getByText('只读成员', { exact: true }).waitFor()
  assert.equal(await button(b, '编辑段落').count(), 0)
  const patch = a.waitForResponse((r) => r.request().method() === 'PATCH')
  await permission.selectOption('edit')
  assert.equal((await patch).status(), 200)
  await a.keyboard.press('Escape')
  await b.reload()
  for (const page of [a, b]) await button(page, '编辑段落').click()
  await a.getByLabel('段落 1').fill('主持人版本')
  await a.getByLabel('说话人').first().fill('陈晨')
  await a.getByLabel('结束 (ms)').first().fill('1900')
  await b.getByLabel('段落 1').fill('协作版本')
  await put(a, 200)
  await put(b, 409)
  await button(b, '保留我的修改').waitFor()
  assert.equal(await b.getByLabel('段落 1').inputValue(), '协作版本')
  assert.equal(await b.getByLabel('结束 (ms)').first().inputValue(), '1900')
  assert.ok(
    await b.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  )
  await b.screenshot({ path: out + '/conflict.png', fullPage: true })
  await button(b, '保留我的修改').click()
  await put(b, 200)
  await b.getByText('协作版本', { exact: false }).first().waitFor()
  await button(a, '管理成员').click()
  await button(a, '移除成员').click()
  await button(a, '移除').click()
  await a.getByText('仅自己可见').waitFor()
  const revoked = b.waitForResponse((r) =>
    r.url().endsWith('/api/transcripts/' + tid),
  )
  await b.reload()
  assert.equal((await revoked).status(), 404)
  assert.deepEqual(errors, [])
  console.log('view, edit, conflict, merge, retry and revocation passed')
} catch (error) {
  if (a) await a.screenshot({ path: out + '/owner.png' })
  if (b) await b.screenshot({ path: out + '/member.png' })
  console.log(errors)
  throw error
} finally {
  await browser.close()
}
