// Live status first. Simulated GPU failures and selection POSTs stay in the test page.
// --offline exercises a compiled frontend against entirely intercepted synthetic routes.
const assert = require('node:assert/strict')
const offline = process.argv[2] === '--offline'
const platform = offline ? 'https://offline.invalid' : require('./client.cjs').platform

async function verify(page, actual, screenshot) {
  const panel = page.locator('section.processing')
  const services = actual.services.filter(s => ['llama-cpp', 'comfyui'].includes(s.id))
  assert.equal(services.length, 2)
  for (const { id, compute } of services) {
    assert.ok(['cpu', 'cuda'].includes(compute.processor))
    assert.ok(compute.effective === compute.processor ||
      (compute.proven === false && compute.processor === 'cuda' && !compute.effective))
    const card = panel.locator('[data-role="' + id + '"]')
    assert.ok((await card.innerText()).includes(compute.model))
    assert.equal(await card.locator('.device').innerText(), !compute.effective ? 'Unconfirmed'
      : compute.processor === 'cpu' ? 'CPU' : 'GPU')
    assert.equal(await card.getByRole('button').count(), compute.selector ? 1 : 0)
  }
  assert.equal(await panel.locator('input, select, a').count(), 0)
  assert.match(await panel.locator('.embeddings').innerText(), /MiniLM · CPU/)
  await screenshot(page, 'processors-live')
  const fixture = structuredClone(actual)
  const text = fixture.services.find(s => s.id === 'llama-cpp')
  const image = fixture.services.find(s => s.id === 'comfyui')
  const card = (role, n) => ({
    ...role.compute, processor: 'cuda', effective: 'cuda', location: 'worker',
    device: 'GPU-abcdef0' + n + '-0123-4123-8123-0123456789ab',
    gpu: { name: 'NVIDIA Test Device ' + n, driver: '575.01', totalMiB: 8192,
      usedMiB: 2048, freeMiB: 6144, utilization: 62, temperature: n === 1 ? 56 : null }
  })
  text.compute = card(text, 1)
  image.compute = card(image, 2)
  await page.route(platform + '/api/status', route => route.fulfill({ json: fixture }))
  await page.reload()
  await panel.locator('.gpuMetrics').first().waitFor()
  assert.equal(await panel.locator('progress').count(), 2)
  assert.equal(await panel.locator('progress').first().getAttribute('value'), '25')
  assert.match(await panel.innerText(), /2\.0 \/ 8\.0 GiB/)
  assert.match(await panel.innerText(), /56 °C/)
  assert.match(await panel.innerText(), /Temp —/)
  await screenshot(page, 'processors-simulated-cuda')
  image.compute = { ...image.compute, effective: null, issue: 'gpu_unavailable', gpu: null }
  image.state = 'degraded'
  image.ready = false
  fixture.healthy = false
  await page.reload()
  await panel.getByText(/GPU unavailable/).waitFor()
  assert.equal(await panel.locator('progress').count(), 1)
  assert.equal(await panel.locator('[data-role="comfyui"] .device').innerText(), 'Unconfirmed')
  assert.equal(await page.locator('table.services tbody button').count(), 4)
  await screenshot(page, 'processors-simulated-outage')
  for (const width of [768, 375, 320]) {
    await page.setViewportSize({ width, height: 820 })
    assert.ok(await panel.evaluate(node => node.scrollWidth <= node.clientWidth))
    if (width === 375) await screenshot(page, 'processors-simulated-mobile')
  }
  const revision = 'a'.repeat(64)
  const shared = { ...card(text, 1), location: 'external', proven: true, activity: 'idle', cache: 'verified',
    selector: { revision, destinations: ['cpu', 'gpu'] } }
  text.compute = shared
  image.compute = { ...shared, model: 'Synthetic image model', effective: null, proven: false,
    gpu: null, activity: 'unknown', issue: 'route_failed' }
  const posts = []
  await page.route(platform + '/api/processors/**', async route => {
    const request = route.request()
    posts.push({ method: request.method(), url: request.url(), payload: request.postDataJSON() })
    await route.fulfill({ status: 403, json: { error: 'denied' } })
  })
  await page.reload()
  const group = panel.locator('[data-role="comfyui"]')
  const cpu = group.getByRole('button', { name: 'Switch images and edits to CPU' })
  await cpu.waitFor()
  assert.equal(await panel.locator('progress').count(), 1)
  assert.equal(await page.locator('table.services tbody button').count(), 2)
  await cpu.click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  assert.equal(posts.length, 0)
  await cpu.click()
  await dialog.getByRole('button', { name: 'Switch to CPU' }).click()
  await page.getByRole('alert').filter({ hasText: /Selection denied/ }).waitFor()
  assert.equal(posts.length, 1)
  assert.equal(posts[0].url, platform + '/api/processors/comfyui/select')
  assert.equal(posts[0].method, 'POST')
  assert.match(posts[0].payload.requestId, /^[0-9a-f-]{36}$/)
  assert.deepEqual(posts[0].payload, { destination: 'cpu', revision, requestId: posts[0].payload.requestId })
  image.compute = { ...image.compute, pending: true }
  await page.reload()
  await cpu.waitFor()
  assert.ok(await cpu.isDisabled())
  assert.ok(await panel.getByRole('button', { name: 'Switch chat and vision to CPU' }).isEnabled())
  assert.ok(await panel.evaluate(node => node.scrollWidth <= node.clientWidth))
  await screenshot(page, 'processors-shared-pending')
  const pending = { ...fixture, selecting: true, services: [], events: [
    { op: 'select', service: 'comfyui', result: 'running', started: actual.checkedAt, destination: 'cpu' }
  ] }
  await page.route(platform + '/api/status', route => route.fulfill({ json: pending }), { times: 1 })
  await page.reload()
  await page.getByText('Switching ComfyUI to CPU…').first().waitFor()
  await cpu.waitFor()
  assert.equal(posts.length, 1, 'Reconnecting may only observe the operation')
  fixture.healthy = true
  Object.assign(image, { ready: true, state: 'ready', running: true })
  const gpu = group.getByRole('button', { name: 'Switch images and edits to GPU' })
  for (const standby of ['offline', 'busy', 'incompatible', 'ready']) {
    image.compute = { processor: 'cpu', effective: 'cpu', location: 'local', model: 'Synthetic',
      standby, selector: shared.selector, device: null, gpu: null, issue: null }
    await page.reload()
    await group.getByText('GPU worker ' + standby, { exact: true }).waitFor()
    assert.equal(await gpu.isEnabled(), standby === 'ready')
    assert.equal(await group.locator('.device').innerText(), 'CPU')
    assert.equal(await page.locator('table.services tbody button').count(), 3)
    assert.ok(await panel.evaluate(node => node.scrollWidth <= node.clientWidth))
  }
  assert.equal(posts.length, 1)
  console.log('Shared metrics, CPU recovery, GPU standby, stale denial, cancellation and reconnect passed')
}

async function preview() {
  const { chromium } = require('playwright')
  const path = require('node:path')
  const browser = await chromium.launch({ executablePath: process.env.LOCALAI_BROWSER || undefined, headless: true })
  try {
    const ctx = await browser.newContext({ serviceWorkers: 'block' })
    const data = { mode: 'dev', checkedAt: new Date().toISOString(), healthy: true, complete: true, events: [],
      services: ['open-webui','llama-cpp','comfyui','searxng','traefik','backend','frontend'].map(id => ({
        id, state: 'ready', running: true, ready: true, compute: ['llama-cpp','comfyui'].includes(id) ?
          { location: 'local', model: 'Synthetic', processor: 'cpu', effective: 'cpu' } : undefined
      })) }
    await ctx.route('**/*', route => {
      const url = new URL(route.request().url())
      if (url.origin !== platform) return route.abort()
      if (url.pathname === '/api/status') return route.fulfill({ json: data })
      if (url.pathname === '/api/session') return route.fulfill({ json: { csrf: 'synthetic' } })
      if (url.pathname !== '/' && !/^\/assets\/[A-Za-z0-9_-]+\.(css|js)$/.test(url.pathname)) return route.abort()
      return route.fulfill({ path: path.join(process.cwd(), 'dist', url.pathname === '/' ? 'index.html' : url.pathname) })
    })
    const page = await ctx.newPage()
    page.setDefaultTimeout(10000)
    await page.goto(platform)
    await page.locator('section.processing').waitFor()
    await verify(page, data, async () => {})
    console.log('Offline UI only. No guest or inference requests.')
  } finally {
    await browser.close()
  }
}

if (offline) {
  preview().catch(error => { console.error(error); process.exitCode = 1 })
} else {
  const { run, loginOps, screenshot } = require('./client.cjs')
  const { status } = require('./restart.cjs')
  run(async ({ page, context }) => {
    await loginOps(page)
    await verify(page, await status(context), screenshot)
  })
}
