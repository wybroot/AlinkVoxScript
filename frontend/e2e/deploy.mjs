/* global document, URL */
import { readFileSync } from 'node:fs'
import { createHash } from 'node:crypto'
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
const verify = process.env.VERIFY_TRANSCRIPT
const firstLogin = !verify && process.env.FIRST_LOGIN
const password = firstLogin
  ? readFileSync('/qa/admin.password', 'utf8').trim()
  : ''
const changed = readFileSync('/qa/test.password', 'utf8').trim()
const base = process.env.BASE_URL || 'https://localhost:8443'
try {
  const page = await browser.newPage({ ignoreHTTPSErrors: true })
  page.setDefaultTimeout(15000)
  const fill = (name, v) => page.getByLabel(name, { exact: true }).fill(v)
  const click = (name) =>
    page.getByRole('button', { name, exact: true }).click()
  page.on('response', (r) => {
    if (r.status() >= 400)
      process.stderr.write(r.status() + ' ' + new URL(r.url()).pathname + '\n')
  })
  await page.goto(base)
  await fill('用户名', 'admin')
  await fill('密码', firstLogin ? password : changed)
  await click('登录')
  if (firstLogin) {
    await fill('初始密码', password)
    await fill('新密码', changed)
    await fill('确认新密码', changed)
    await click('保存密码并进入')
  }
  if (verify) {
    assert.match(verify, /^[0-9a-f-]{36}$/i)
    await page.getByRole('button', { name: '上传文件', exact: true }).waitFor()
    await page.goto(base + '/transcripts/' + verify)
  } else {
    await click('上传文件')
    await page
      .getByLabel('音频或视频文件', { exact: true })
      .setInputFiles('/qa/minute.wav')
    await fill('标题', '部署验收')
    await click('开始转写')
  }
  await page.waitForURL(/\/transcripts\/[^/]+/, { timeout: 60000 })
  await page.locator('.segment-list li').first().waitFor({ timeout: 120000 })
  await page.waitForFunction(
    () => document.querySelector('audio')?.readyState >= 1,
  )
  assert.equal(new URL(page.url()).protocol, 'https:')
  const rows = await page.locator('.segment-list li').allTextContents()
  const media = await page.request.get(
    await page.locator('audio').evaluate((el) => el.currentSrc),
  )
  assert.equal(media.status(), 200)
  const audio = await media.body()
  assert.ok(audio.length > 0)
  const digest = createHash('sha256')
    .update(JSON.stringify(rows))
    .update(audio)
    .digest('hex')
  if (process.env.EXPECT_SHA256) assert.equal(digest, process.env.EXPECT_SHA256)
  process.stdout.write(
    JSON.stringify({
      id: new URL(page.url()).pathname.split('/').pop(),
      segments: rows.length,
      bytes: audio.length,
      sha256: digest,
    }) + '\n',
  )
  if (!verify && process.env.TEST_STRUCTURED) {
    const detail = page.url()
    await page.goto(base + '/admin')
    const engine = '验收模拟摘要'
    const row = page.locator('section').filter({ hasText: engine })
    await page.locator('section').first().waitFor()
    if (!(await row.count())) {
      await click('新增引擎')
      await page.getByLabel('名称').fill(engine)
      await page.locator('form select').selectOption('mock_llm')
      await click('保存')
      await row.waitFor()
    }
    if (await row.getByText('设为默认').count())
      await row.getByText('设为默认').click()
    await row.getByText('默认', { exact: true }).waitFor()
    await page.getByText('摘要模板', { exact: true }).first().click()
    const template = '验收结构化'
    await page.getByText('待办提取', { exact: true }).waitFor()
    if (!(await page.getByText(template, { exact: true }).count())) {
      await click('新增模板')
      await page.getByLabel('名称').fill(template)
      await page.getByLabel('提示词').fill('会议纪要 {{title}} {{transcript}}')
      await page.getByLabel('输出格式').selectOption('structured')
      await click('保存')
      await page.getByText(template, { exact: true }).waitFor()
    }
    await page.goto(detail)
    await page.locator('summary').click()
    await page.locator('.summary .n-select').first().click()
    await page.getByText(template, { exact: true }).last().click()
    await click('生成摘要')
    await page.locator('.structured').getByText('待办事项').waitFor()
    for (const width of [1280, 375]) {
      await page.setViewportSize({ width, height: 900 })
      assert(
        await page.evaluate(
          () =>
            document.documentElement.scrollWidth <=
            document.documentElement.clientWidth,
        ),
      )
      await page.screenshot({
        path: '/qa/summary-' + width + '.png',
        fullPage: true,
      })
    }
  }
} finally {
  await browser.close()
}
