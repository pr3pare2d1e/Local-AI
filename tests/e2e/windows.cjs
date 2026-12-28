// Run once per separately prepared lab state. Never start, stop or select a worker here.
const { randomUUID } = require('node:crypto')
const assert = require('node:assert/strict')
const variant = process.env.LOCALAI_CASE
assert.ok(['windows-ready', 'windows-outage', 'cpu-pending'].includes(variant), 'Choose a Windows test case')
const { run, platform, loginOps, request } = require('./client.cjs')
const root = platform + '/api/'
const endpoint = root + 'services/comfyui/restart'
const remote = variant !== 'cpu-pending'
const outage = variant === 'windows-outage'
const expected = ['backend', 'comfyui', 'frontend', 'llama-cpp', 'open-webui', 'searxng', 'traefik']
const button = { name: 'Restart ComfyUI', exact: true }

function checkSnapshot(data) {
  // Fail with a static message only. Never print a response or a session.
  const forbidden = /"(prompt|prompt_id|request|requestId|workflow|queue|history|filename|inputSha256|outputSha256|csrf|token|password|run)"\s*:/i
  assert.ok(!forbidden.test(JSON.stringify(data)), 'Private worker data in operations status')
  assert.ok(data.complete && data.healthy === !outage, 'Wrong overall health')
  assert.deepEqual(data.services.map(s => s.id).sort(), expected)
  const service = id => data.services.find(row => row.id === id)
  for (const row of data.services) {
    if (row.id !== 'comfyui') assert.ok(row.ready && row.state === 'ready', 'An unrelated service is unavailable')
  }
  const text = service('llama-cpp').compute
  assert.ok(text.location === 'local' && text.processor === 'cpu' && text.effective === 'cpu')
  const image = service('comfyui')
  assert.equal(image.state, outage ? 'degraded' : 'ready')
  const info = image.compute
  assert.equal(info.location, remote ? 'external' : 'local')
  assert.equal(info.processor, remote ? 'cuda' : 'cpu')
  assert.equal(info.effective, outage ? null : info.processor)
  if (!remote) {
    assert.ok(info.releasePending === true && info.gpu === null && info.device === null)
  } else if (outage) {
    assert.ok(info.issue === 'route_failed' && info.activity === 'unknown' && info.gpu === null)
  } else {
    assert.ok(!info.issue && ['idle', 'busy'].includes(info.activity) && image.route === true)
    assert.ok(info.device.startsWith('GPU-') && info.gpu.totalMiB > 0 && info.gpu.usedMiB >= 0)
  }
  return data
}

async function snapshot(response) {
  assert.equal(response.status(), 200, 'Live health request failed')
  return checkSnapshot(await response.json())
}

async function checkControls(page) {
  const panel = page.locator('section.processing')
  const image = panel.locator('[data-role="comfyui"]')
  const table = page.locator('table.services tbody')
  const row = table.getByRole('row').filter({ hasText: 'ComfyUI' })
  assert.equal(await table.getByRole('row').count(), 7)
  assert.equal(await panel.locator('button, input, select, a').count(), 0)
  assert.equal(await table.getByRole('button').count(), remote ? 3 : 4)
  assert.equal(await row.getByRole('button', button).count(), remote ? 0 : 1)
  assert.equal(await panel.locator('[data-role="llama-cpp"] .device').innerText(), 'CPU')
  assert.equal(await image.locator('.device').innerText(), outage ? 'Unconfirmed' : remote ? 'GPU' : 'CPU')
  assert.equal(await image.locator('progress').count(), remote && !outage ? 1 : 0)
  if (remote) {
    await row.getByText('Managed on Windows', { exact: true }).waitFor()
    await image.getByText(outage ? /Windows worker unreachable/ : /Windows · (Idle|Busy)/).waitFor()
  } else {
    await image.getByText('Windows GPU release pending', { exact: true }).waitFor()
    await row.getByRole('button', button).click()
    await page.getByRole('dialog').waitFor()
    await page.keyboard.press('Escape')
    await page.getByRole('dialog').waitFor({ state: 'hidden' })
  }
}

async function denied(response) {
  assert.equal(response.status(), 403, 'Expected a denial at the trusted runner')
  assert.ok((await response.json()).error === 'denied', 'Request rejected for the wrong reason')
}

function verifyAudit(before, after) {
  const [event, ...history] = after.events
  assert.ok(event.op === 'restart' && event.service === 'comfyui' && event.result === 'denied')
  assert.ok(JSON.stringify(history) === JSON.stringify(before.events.slice(0, 24)), 'Expected exactly one denial')
  for (const prior of before.services) {
    assert.ok(prior.since === after.services.find(row => row.id === prior.id).since, 'A service was interrupted')
  }
}

async function recoveryDenials(page, context, status) {
  const session = await request(context, root + 'session')
  assert.equal(session.status(), 200)
  const headers = { origin: platform, 'x-csrf-token': (await session.json()).csrf }
  const options = { method: 'POST', headers, data: { requestId: randomUUID() } }
  const before = await status()
  assert.equal((await request(context, root + 'services/all/restart', options)).status(), 400)
  await denied(await request(context, endpoint, options))
  await denied(await request(context, endpoint, options))
  const direct = await status()
  verifyAudit(before, direct)
  console.log('Direct denial, replay and audit verified')

  // Simulate only an old CPU view in this tab. The live installation, operator
  // session, confirmation POST, runner response and denial audit stay real.
  const old = structuredClone(direct)
  const image = old.services.find(row => row.id === 'comfyui')
  Object.assign(image, { running: true, state: 'ready', ready: true, route: true })
  image.compute = { model: image.compute.model, location: 'local', processor: 'cpu',
    effective: 'cpu', device: null, gpu: null, issue: null }
  old.healthy = true
  await page.route(root + 'status', route => route.fulfill({ json: old }), { times: 1 })
  await page.reload()
  await page.getByRole('button', button).click()
  const dialog = page.getByRole('dialog')
  await dialog.waitFor()
  const stillExternal = await status()
  const result = page.waitForResponse(r => r.url() === endpoint && r.request().method() === 'POST')
  await dialog.getByRole('button', button).click()
  // Chrome may discard the unread error body after fetch throws. Verify the
  // HTTP denial here and the exact cause in the real runner audit below.
  assert.equal((await result).status(), 403)
  console.log('Stale confirmation POST denied')
  await page.locator('.alert').first().waitFor()
  verifyAudit(stillExternal, await status())
  console.log('Stale confirmation and second denial verified')
  await page.reload()
  await page.locator('table.services tbody tr').first().waitFor({ timeout: 60000 })
  await checkControls(page)
}

run(async ({ context, page }) => {
  const status = async () => snapshot(await request(context, root + 'status'))
  assert.equal((await request(context, root + 'status')).status(), 401)
  await loginOps(page)
  await status()
  await checkControls(page)
  console.log('Authenticated controls verified')
  const checked = page.waitForResponse(root + 'check', { timeout: 60000 })
  const refreshed = page.waitForResponse(root + 'status', { timeout: 65000 })
  await page.getByRole('button', { name: 'Run health check' }).click()
  await snapshot(await checked)
  await snapshot(await refreshed)
  await page.locator(outage ? '.alert' : '.notice').first().waitFor()
  // This is the next scheduled poll, independent of the manual check.
  await snapshot(await page.waitForResponse(root + 'status', { timeout: 70000 }))
  await checkControls(page)
  console.log('Manual and scheduled checks verified')
  if (remote) await recoveryDenials(page, context, status)
  await page.getByRole('button', { name: 'Sign out' }).click()
  await page.locator('#password').waitFor()
  assert.equal((await request(context, root + 'status')).status(), 401)
  console.log('Windows lab operations passed', variant)
})
