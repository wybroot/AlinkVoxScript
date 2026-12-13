/* global document, localStorage, navigator, WebSocket, location, isSecureContext */
import assert from 'node:assert/strict'
import process from 'node:process'
const { chromium } = await import(
  process.env.PLAYWRIGHT_MODULE || '/pw/node_modules/playwright-core/index.mjs'
)
const browser = await chromium.launch({
  args: [
    '--no-sandbox',
    '--use-fake-ui-for-media-stream',
    '--use-fake-device-for-media-stream',
    ...(process.env.TEST_TLS_PIN
      ? ['--ignore-certificate-errors-spki-list=' + process.env.TEST_TLS_PIN]
      : []),
  ],
  executablePath:
    process.env.CHROMIUM_PATH ||
    '/ms-playwright/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell',
})
const base = process.env.BASE_URL || 'http://localhost:5180'
try {
  for (const width of [1280, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 850 } })
    page.setDefaultTimeout(8000)
    const requests = []
    let received = 0
    await page.addInitScript(() =>
      localStorage.setItem(
        'auth',
        JSON.stringify({
          access_token: 'test',
          refresh_token: 'test',
          user: { id: 'me', role: 'user' },
        }),
      ),
    )
    await page.route(base + '/api/**', (route) => {
      if (route.request().method() !== 'GET')
        requests.push(route.request().method())
      const url = route.request().url()
      if (url.endsWith('/live-sessions') || url.endsWith('/live-sessions/test'))
        return route.fulfill({
          json: {
            id: 'test',
            host_id: 'me',
            title: '试音会议',
            language: 'zh',
            status: 'live',
            source_type: 'browser',
            received_ms: received,
          },
        })
      if (url.includes('/test/start'))
        return route.fulfill({ json: { capture_token: 'testing' } })
      if (url.includes('/test/segments'))
        return route.fulfill({ json: { segments: [], has_more: false } })
      return route.fulfill({
        json: route.request().url().endsWith('/defaults')
          ? { save_audio: false }
          : [],
      })
    })
    await page.goto(base + '/live/new')
    await page.getByLabel('会话标题', { exact: true }).fill('拾音测试')
    const button = (name) => page.getByRole('button', { name, exact: true })
    if (!(await page.evaluate(() => isSecureContext))) {
      assert.ok(await button('开始转写').isDisabled())
      const url = await page.getByText('切换到 HTTPS').getAttribute('href')
      assert.ok(url.startsWith('https://') && url.endsWith('/live/new'))
      await page.close()
      continue
    }
    await page.evaluate(() => {
      const proto = globalThis.AudioBufferSourceNode.prototype
      const start = proto.start
      proto.start = function (...args) {
        globalThis.preview = {
          duration: this.buffer.duration,
          sound: this.buffer.getChannelData(0).some((sample) => sample !== 0),
          track: globalThis.track.readyState,
        }
        return start.apply(this, args)
      }
      const get = navigator.mediaDevices.getUserMedia.bind(
        navigator.mediaDevices,
      )
      let denied = true
      navigator.mediaDevices.getUserMedia = async (options) => {
        if (denied) {
          denied = false
          throw new globalThis.DOMException('denied', 'NotAllowedError')
        }
        if (globalThis.failNext) {
          globalThis.failNext = false
          throw new globalThis.DOMException('busy', 'NotReadableError')
        }
        if (globalThis.delayNext) {
          globalThis.delayNext = false
          await new Promise((resolve) => {
            globalThis.allowInput = resolve
          })
        }
        const stream = await get(options)
        globalThis.track = stream.getAudioTracks()[0]
        return stream
      }
    })
    await button('麦克风试音').click()
    await page.getByText(/麦克风权限被拒绝/).waitFor()
    const delayInput = () =>
      page.evaluate(() => {
        globalThis.delayNext = true
      })
    for (const action of ['刷新输入设备', '开始转写']) {
      await delayInput()
      await button(action).click()
      await button('取消等待').click()
      await page.evaluate(() => {
        globalThis.track = undefined
        globalThis.allowInput()
      })
      await page.waitForFunction(() => globalThis.track?.readyState === 'ended')
      assert.deepEqual(requests, [])
    }
    await button('麦克风试音').click()
    await page.waitForFunction(() => document.querySelector('meter')?.value > 0)
    assert.ok(
      await page.evaluate(
        () =>
          document.documentElement.scrollWidth <=
          document.documentElement.clientWidth,
      ),
    )
    await button('停止试音').click()
    await page.waitForFunction(() => globalThis.track.readyState === 'ended')
    assert.deepEqual(requests, [])
    if (base.startsWith('https:')) {
      // Exercise the real proxy upgrade, without starting a meeting.
      const code = await page.evaluate(
        () =>
          new Promise((resolve) => {
            const ws = new WebSocket(
              'wss://' +
                location.host +
                '/ws/capture/00000000-0000-0000-0000-000000000000',
              ['pcm.v1'],
            )
            ws.onclose = (e) => resolve(e.code)
          }),
      )
      assert.equal(code, 4001)
    }
    await button('刷新输入设备').click()
    await page.waitForFunction(() => globalThis.track.readyState === 'ended')
    const selectDevice = async (name) => {
      await page.locator('.mic-setup .n-select, .live-input .n-select').click()
      await page.getByText(name, { exact: true }).click()
    }
    const verifyDevice = async (name) => {
      await page.waitForFunction(
        (name) =>
          globalThis.track?.label === name &&
          globalThis.track.readyState === 'live',
        name,
      )
      const label = await page.evaluate(async () => {
        const id = globalThis.track.getSettings().deviceId
        return (await navigator.mediaDevices.enumerateDevices()).find(
          (d) => d.deviceId === id,
        )?.label
      })
      assert.equal(label, name)
    }
    await selectDevice('Fake Audio Input 1')
    await button('麦克风试音').click()
    await verifyDevice('Fake Audio Input 1')
    await page.waitForFunction(() => document.querySelector('meter')?.value > 0)
    await page.evaluate(() => {
      globalThis.track.enabled = false
    })
    const silent = page.getByText(/连续 5 秒输入为零/)
    await silent.waitFor()
    await page.evaluate(() => {
      globalThis.track.enabled = true
    })
    await silent.waitFor({ state: 'hidden' })
    await button('回听试音').click()
    await button('停止回听').waitFor()
    assert.deepEqual(await page.evaluate(() => globalThis.preview), {
      duration: 5,
      sound: true,
      track: 'ended',
    })
    await button('停止回听').click()
    assert.deepEqual(requests, [])
    await button('麦克风试音').click()
    await verifyDevice('Fake Audio Input 1')
    await page.evaluate(() => {
      globalThis.oldTrack = globalThis.track
    })
    await delayInput()
    await selectDevice('Fake Audio Input 2')
    await button('取消等待').waitFor()
    await page.evaluate(() => {
      globalThis.oldTrack.dispatchEvent(new globalThis.Event('ended'))
      globalThis.allowInput()
    })
    await verifyDevice('Fake Audio Input 2')
    await page.waitForFunction(
      () =>
        globalThis.oldTrack.readyState === 'ended' &&
        document.querySelector('meter')?.value > 0,
    )
    const track = await page.evaluate(() => globalThis.track.id)
    const messages = []
    const frame = new Promise((resolve) => {
      page.routeWebSocket('**/ws/capture/test', (socket) => {
        socket.onMessage((message) => {
          if (messages.length < 2)
            messages.push(
              typeof message === 'string' ? JSON.parse(message).type : 'pcm',
            )
          if (typeof message !== 'string') resolve(message.length)
        })
        socket.send(JSON.stringify({ type: 'state', status: 'live' }))
      })
    })
    await button('开始转写').click()
    await page.getByText('采集中', { exact: true }).waitFor()
    assert.equal(await Promise.race([frame, page.waitForTimeout(4000)]), 640)
    assert.deepEqual(messages, ['start', 'pcm'])
    assert.equal(await page.evaluate(() => globalThis.track.id), track)
    await page
      .getByText('当前拾音：Fake Audio Input 2', { exact: true })
      .waitFor()
    received = 4200
    await page.getByText('服务端已接收 00:04').waitFor()
    if (width === 1280) {
      const stalled = page.getByText(/服务端接收时长未增加/)
      await stalled.waitFor({ timeout: 13000 })
      received = 15000
      await stalled.waitFor({ state: 'hidden' })
    }
    await page.evaluate(() => {
      globalThis.failNext = true
    })
    await selectDevice('Fake Audio Input 1')
    await page.getByText(/仍使用原设备：Fake Audio Input 2/).waitFor()
    await verifyDevice('Fake Audio Input 2')
    assert.equal(await page.evaluate(() => globalThis.track.id), track)
    await selectDevice('Fake Audio Input 1')
    await verifyDevice('Fake Audio Input 1')
    await page
      .getByText('当前拾音：Fake Audio Input 1', { exact: true })
      .waitFor()
    await page.evaluate(() =>
      globalThis.track.dispatchEvent(new globalThis.Event('ended')),
    )
    await page.getByText('拾音已暂停', { exact: true }).waitFor()
    await button('恢复拾音').click()
    await verifyDevice('Fake Audio Input 1')
    await page
      .getByText('当前拾音：Fake Audio Input 1', { exact: true })
      .waitFor()
    assert.deepEqual(requests, ['POST', 'POST'])
    await page.addInitScript(() => {
      const media = navigator.mediaDevices
      const get = media.getUserMedia.bind(media)
      globalThis.opened = 0
      media.getUserMedia = async (options) => {
        globalThis.opened++
        const stream = await get(options)
        globalThis.track = stream.getAudioTracks()[0]
        return stream
      }
    })
    await page.goto(base + '/live/new')
    await page
      .locator('.mic-setup .n-select')
      .getByText('Fake Audio Input 1')
      .waitFor()
    assert.equal(await page.evaluate(() => globalThis.opened), 0)
    await page.evaluate(() => {
      const media = navigator.mediaDevices
      const enumerate = media.enumerateDevices.bind(media)
      media.enumerateDevices = async () =>
        ['left', 'right'].map((deviceId) => ({
          deviceId,
          kind: 'audioinput',
          label: 'Fake Audio Input 1',
        }))
      globalThis.restoreDevices = () => {
        media.enumerateDevices = enumerate
        media.dispatchEvent(new globalThis.Event('devicechange'))
      }
      media.dispatchEvent(new globalThis.Event('devicechange'))
    })
    await page.getByText('存在同名设备，请重新选择').waitFor()
    await page.evaluate(() => globalThis.restoreDevices())
    await page
      .locator('.mic-setup .n-select')
      .getByText('Fake Audio Input 1')
      .waitFor()
    assert.equal(await page.evaluate(() => globalThis.opened), 0)
    await button('麦克风试音').click()
    await verifyDevice('Fake Audio Input 1')
    await button('停止试音').click()
    await page.close()
  }
} finally {
  await browser.close()
}
