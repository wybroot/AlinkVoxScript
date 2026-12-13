import assert from 'node:assert/strict'
import fs from 'node:fs'
import process from 'node:process'
const { chromium } = await import(
  process.env.PLAYWRIGHT_MODULE || '/pw/node_modules/playwright-core/index.mjs'
)
const out = process.env.EVIDENCE_DIR || '/evidence'
const { username, password, id } = JSON.parse(
  fs.readFileSync(out + '/sm26.json'),
)
const browser = await chromium.launch({
  env: { ...process.env, LANG: 'C.UTF-8' },
  executablePath:
    process.env.CHROMIUM_PATH ||
    '/ms-playwright/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell',
  args: ['--no-sandbox'],
})
const page = await browser.newPage()
const click = (name) => page.getByRole('button', { name, exact: true }).click()
const base = process.env.BASE_URL || 'http://localhost:5180'
try {
  await page.goto(base)
  await page.getByLabel('用户名').fill(username)
  await page.getByLabel('密码', { exact: true }).fill(password)
  await click('登录')
  const stats = async () => {
    await page.goto(base + '/admin')
    const response = page.waitForResponse((r) =>
      r.url().endsWith('/api/admin/storage/stats'),
    )
    await page.getByText('存储用量', { exact: true }).click()
    return (await response).json()
  }
  await page.getByRole('heading', { name: '我的转写' }).waitFor()
  const before = await stats()
  await page.goto(base)
  await click('上传文件')
  await page
    .getByLabel('音频或视频文件', { exact: true })
    .setInputFiles(out + '/minute.wav')
  await page.getByLabel('标题', { exact: true }).fill('一分钟存储验收')
  await click('开始转写')
  await page.waitForURL(/\/transcripts\/[0-9a-f-]+/, { timeout: 60000 })
  await page.locator('.segment-list li').first().waitFor({ timeout: 120000 })
  const after = await stats()
  const delta = (kind) =>
    after.by_kind.find((k) => k.kind === kind).size_bytes -
    (before.by_kind.find((k) => k.kind === kind)?.size_bytes || 0)
  const original = delta('upload_original'),
    playback = delta('playback_audio')
  assert.equal(original, fs.statSync(out + '/minute.wav').size)
  assert(playback > 0)
  assert.equal(
    after.top_users.find((u) => u.owner_id === id).size_bytes,
    original + playback,
  )
  await page
    .getByText(/播放音频 ·/)
    .first()
    .waitFor()
  await page.screenshot({ path: out + '/sm26.png', fullPage: true })
  process.stdout.write(JSON.stringify({ original, playback }))
} finally {
  await browser.close()
}
