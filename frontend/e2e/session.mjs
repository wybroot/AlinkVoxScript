/* global localStorage,URL,setTimeout */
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
const base = process.env.BASE_URL || 'http://localhost:5180'
const session = {
  access_token: 'original',
  refresh_token: 'old',
  user: {
    id: 'me',
    username: 'test',
    display_name: '测试用户',
    role: 'user',
    must_change_password: false,
  },
}
try {
  const context = await browser.newContext({
    storageState: {
      cookies: [],
      origins: [
        {
          origin: base,
          localStorage: [{ name: 'auth', value: JSON.stringify(session) }],
        },
      ],
    },
  })
  context.setDefaultTimeout(8000)
  let expired = false,
    refreshes = 0,
    changes = 0
  await context.route(base + '/api/**', async (route) => {
    const request = route.request(),
      path = new URL(request.url()).pathname
    if (path === '/api/auth/refresh') {
      if (expired)
        return route.fulfill({
          status: 401,
          json: { code: 'AUTH_TOKEN_REVOKED' },
        })
      refreshes++
      await new Promise((resolve) => setTimeout(resolve, 250))
      return route.fulfill({
        json: { access_token: 'rotated', refresh_token: 'renewed' },
      })
    }
    if (path === '/api/auth/login') {
      expired = false
      return route.fulfill({
        json: {
          ...session,
          access_token: 'rotated',
          user: { ...session.user, must_change_password: true },
        },
      })
    }
    if (expired || request.headers().authorization !== 'Bearer rotated')
      return route.fulfill({
        status: 401,
        json: { code: 'AUTH_TOKEN_INVALID' },
      })
    if (path === '/api/auth/change-password') {
      changes++
      return route.fulfill({ status: 204 })
    }
    if (path === '/api/auth/me')
      return route.fulfill({
        json: { ...session.user, must_change_password: false },
      })
    if (path === '/api/transcripts/draft')
      return route.fulfill({
        json: {
          id: 'draft',
          title: '登录回跳测试',
          source_type: 'live',
          status: 'failed',
          speakers: [],
          tags: [],
          my_permission: 'owner',
          audio_saved: false,
        },
      })
    if (path.endsWith('/segments'))
      return route.fulfill({
        json: { items: [], total: 0, page: 1, page_size: 100 },
      })
    if (path === '/api/transcripts')
      return route.fulfill({ json: { items: [], page: 1, total: 0 } })
    if (path === '/api/me/summary-preference')
      return route.fulfill({ json: { trigger: null, default: 'manual' } })
    return route.fulfill({ json: [] })
  })
  const first = await context.newPage(),
    second = await context.newPage()
  await second.setViewportSize({ width: 375, height: 850 })
  const pages = [first, second]
  await Promise.all(pages.map((page) => page.goto(base)))
  for (const page of pages)
    await page.getByText('暂无转写记录，上传第一个文件吧').waitFor()
  assert.equal(refreshes, 1)
  const click = (name) =>
    second.getByRole('button', { name, exact: true }).click()
  await click('个人偏好')
  await click('修改密码')
  await second.getByLabel('当前密码', { exact: true }).fill('temporary-old')
  await second.getByLabel('新密码', { exact: true }).fill('temporary-new')
  await second.getByLabel('确认新密码', { exact: true }).fill('temporary-new')
  await click('保存密码')
  await second.waitForURL(base + '/')
  assert.equal(changes, 1)
  await click('退出登录')
  for (const page of pages) {
    await page.waitForURL(base + '/login')
    assert.equal(await page.evaluate(() => localStorage.getItem('auth')), null)
    assert.equal(await page.getByText('我的转写').count(), 0)
  }
  expired = true
  await second.evaluate(
    (value) => localStorage.setItem('auth', JSON.stringify(value)),
    session,
  )
  const target = '/transcripts/draft?seq=5'
  await second.goto(base + target)
  await second.waitForURL(
    (url) =>
      url.pathname === '/login' && url.searchParams.get('redirect') === target,
  )
  await second.getByLabel('用户名', { exact: true }).fill('test')
  await second.getByLabel('密码', { exact: true }).fill('temporary')
  await click('登录')
  await second.getByLabel('初始密码', { exact: true }).fill('temporary')
  await second.getByLabel('新密码', { exact: true }).fill('new-temporary')
  await second.getByLabel('确认新密码', { exact: true }).fill('new-temporary')
  await click('保存密码并进入')
  await second.waitForURL(base + target)
  await second.getByRole('heading', { name: '登录回跳测试' }).waitFor()
  assert.equal(changes, 2)
} finally {
  await browser.close()
}
