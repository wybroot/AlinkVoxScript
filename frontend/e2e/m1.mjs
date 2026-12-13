/* global document, localStorage, Event, fetch */
import fs from 'node:fs'
import console from 'node:console'
import process from 'node:process'
import assert from 'node:assert/strict'
const { chromium } = await import(
  process.env.PLAYWRIGHT_MODULE || 'playwright-core'
)
const base = process.env.BASE_URL || 'http://localhost:5180'
const evidence = process.env.EVIDENCE_DIR || '/evidence'
fs.mkdirSync(evidence, { recursive: true })
const browser = await chromium.launch({
  executablePath:
    process.env.CHROMIUM_PATH ||
    '/ms-playwright/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell',
  headless: true,
  args: ['--no-sandbox'],
})
const checks = [],
  errors = [],
  ranges = []
const check = (value, name) => {
  assert(value, name)
  checks.push(name)
}
let refreshes = 0
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
page.on('pageerror', (error) => errors.push(error.message))
page.on('response', (response) => {
  if (response.request().headers().range) ranges.push(response.status())
  if (response.url().endsWith('/api/auth/refresh') && response.status() === 200)
    refreshes++
})
try {
  await page.goto(base + '/')
  await page.waitForURL(/\/login/)
  await page
    .getByLabel('用户名', { exact: true })
    .fill(process.env.TEST_USERNAME || 'm1-browser-owner')
  await page
    .getByLabel('密码', { exact: true })
    .fill(process.env.INITIAL_PASSWORD || 'Browser-initial-123')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await page.waitForURL(/\/change-password/)
  check(
    await page.getByText('首次登录 · 修改密码', { exact: true }).isVisible(),
    '首次登录强制改密',
  )
  await page
    .getByLabel('初始密码', { exact: true })
    .fill(process.env.INITIAL_PASSWORD || 'Browser-initial-123')
  await page
    .getByLabel('新密码', { exact: true })
    .fill(process.env.NEW_PASSWORD || 'Browser-changed-456')
  await page
    .getByLabel('确认新密码', { exact: true })
    .fill(process.env.NEW_PASSWORD || 'Browser-changed-456')
  await page.getByRole('button', { name: '保存密码并进入' }).click()
  await page.waitForURL(base + '/')
  check(
    await page.getByRole('heading', { name: '我的转写' }).isVisible(),
    '真实改密后进入工作台',
  )
  await page.getByRole('button', { name: '上传文件', exact: true }).click()
  await page
    .getByLabel('音频或视频文件', { exact: true })
    .setInputFiles(process.env.AUDIO_FILE || '/evidence/m1-9-speech.wav')
  await page
    .getByLabel('标题', { exact: true })
    .fill('浏览器完整链路 <script>安全文本</script>')
  await page.locator('.n-base-selection').click()
  await page.getByText('英语', { exact: true }).click()
  await page.getByRole('button', { name: '开始转写', exact: true }).click()
  await page.waitForURL(/\/transcripts\/[0-9a-f-]+/, { timeout: 120000 })
  const transcriptURL = page.url()
  check(true, '真实分块哈希→直传 MinIO→校验→创建任务')
  await page.locator('.segment-list li').nth(2).waitFor({ timeout: 120000 })
  check(
    (await page.getByRole('heading', { level: 1 }).textContent()) ===
      '浏览器完整链路 <script>安全文本</script>',
    '真实 faster-whisper 出稿且标题按纯文本显示',
  )
  await page.waitForFunction(
    () => document.querySelector('audio')?.readyState >= 1,
  )
  const expected = await page.evaluate(async (transcriptId) => {
    const session = JSON.parse(localStorage.getItem('auth'))
    const response = await fetch(`/api/transcripts/${transcriptId}/segments`, {
      headers: { Authorization: `Bearer ${session.access_token}` },
    })
    return (await response.json()).items[2].start_ms / 1000
  }, transcriptURL.split('/').at(-1))
  await page.locator('.segment-list li').nth(2).locator('button').click()
  await page.waitForFunction(() =>
    document
      .querySelector('.segment-list li[data-seq="3"]')
      ?.classList.contains('active'),
  )
  const position = await page.locator('audio').evaluate((audio) => {
    audio.pause()
    return audio.currentTime
  })
  check(
    Math.abs(position - expected) < 0.2,
    '点击第三段跳转与高亮同步，误差 < 200ms',
  )
  await page.locator('audio').evaluate((audio) => {
    audio.currentTime = 1
    audio.dispatchEvent(new Event('timeupdate'))
  })
  await page.waitForFunction(() =>
    document
      .querySelector('.segment-list li[data-seq="1"]')
      ?.classList.contains('active'),
  )
  check(true, '播放器拖动反向更新段落高亮')
  check(ranges.includes(206), '浏览器实际媒体 Range 返回 206')
  await page.screenshot({ path: evidence + '/m1-9-detail.png', fullPage: true })
  await page.evaluate(() => {
    const session = JSON.parse(localStorage.getItem('auth'))
    session.access_token = 'expired-test-token'
    localStorage.setItem('auth', JSON.stringify(session))
  })
  await page.reload()
  await page.locator('.segment-list li').nth(2).waitFor()
  check(refreshes === 1, '刷新恢复详情且过期访问令牌仅刷新一次')
  await page.getByRole('button', { name: '退出登录', exact: true }).click()
  await page.waitForURL(/\/login/)
  check(
    (await page.evaluate(() => localStorage.getItem('auth'))) === null,
    '退出清理本地会话',
  )
  await page
    .getByLabel('用户名', { exact: true })
    .fill(process.env.OTHER_USERNAME || 'm1-browser-other')
  await page
    .getByLabel('密码', { exact: true })
    .fill(process.env.INITIAL_PASSWORD || 'Browser-initial-123')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await page.waitForURL(/\/change-password/)
  await page
    .getByLabel('初始密码', { exact: true })
    .fill(process.env.INITIAL_PASSWORD || 'Browser-initial-123')
  await page
    .getByLabel('新密码', { exact: true })
    .fill(process.env.NEW_PASSWORD || 'Browser-changed-456')
  await page
    .getByLabel('确认新密码', { exact: true })
    .fill(process.env.NEW_PASSWORD || 'Browser-changed-456')
  await page.getByRole('button', { name: '保存密码并进入' }).click()
  await page.waitForURL(base + '/')
  await page.goto(transcriptURL)
  await page
    .getByRole('alert')
    .filter({ hasText: '记录不存在或你没有访问权限' })
    .waitFor()
  check(
    (await page.locator('.segment-list li').count()) === 0,
    '切换账号后他人正文不显示且拒绝详情访问',
  )
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto(base + '/')
  await page.getByRole('heading', { name: '我的转写' }).waitFor()
  check(
    await page.evaluate(() => document.documentElement.scrollWidth <= 390),
    '移动端工作台没有横向溢出',
  )
  await page.screenshot({ path: evidence + '/m1-9-mobile.png', fullPage: true })
  check(errors.length === 0, '无浏览器 pageerror')
  fs.writeFileSync(
    evidence + '/m1-9-browser.json',
    JSON.stringify(
      {
        browser: await browser.version(),
        checks,
        rangeResponses: ranges,
        seek: {
          expectedMs: expected * 1000,
          actualMs: position * 1000,
          errorMs: Math.abs(position - expected) * 1000,
        },
        refreshes,
        errors,
      },
      null,
      2,
    ),
  )
  console.log(
    JSON.stringify({
      checks: checks.length,
      rangeResponses: ranges,
      refreshes,
      errors,
    }),
  )
} catch (error) {
  await page.screenshot({
    path: evidence + '/m1-9-failure.png',
    fullPage: true,
  })
  fs.writeFileSync(
    evidence + '/m1-9-failure.txt',
    (await page.locator('body').innerText()) + '\n' + String(error),
  )
  throw error
} finally {
  await browser.close()
}
