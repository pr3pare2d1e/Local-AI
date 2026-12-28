const { assert, run, platform, loginOps, screenshot, request } = require('./client.cjs')
const { checkpoint } = require('./webui.cjs')
const names = { 'llama-cpp': 'llama.cpp', 'open-webui': 'Open WebUI', comfyui: 'ComfyUI', searxng: 'SearXNG' }

async function status(context) {
  const res = await request(context, platform + '/api/status')
  assert.equal(res.status(), 200, 'Cannot read a fresh service status')
  return res.json()
}

async function restart(page, target) {
  assert.ok(Object.hasOwn(names, target), 'Only single allowlisted recoveries')
  const context = page.context()
  const before = await status(context)
  assert.ok(before.services.some(s => s.id === target))
  const events = before.events || []
  const label = 'Restart ' + names[target]
  const endpoint = platform + '/api/services/' + target + '/restart'
  await page.getByRole('button', { name: label, exact: true }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByText(/interrupted/).waitFor()
  const active = page.waitForRequest(r => r.method() === 'POST' && r.url() === endpoint)
  const completed = page.waitForResponse(r => r.url() === endpoint, { timeout: 725000 })
  const start = Date.now()
  await dialog.getByRole('button', { name: label }).click()
  const first = await active
  assert.ok(first)
  const session = await (await request(context, platform + '/api/session')).json()
  const headers = { origin: platform, 'x-csrf-token': session.csrf }
  const data = first.postDataJSON()
  await page.getByText('Restarting ' + names[target] + '…', { exact: true }).waitFor()
  assert.equal(await page.getByRole('button', { name: 'Run health check' }).isDisabled(), true)
  const second = await request(context, endpoint, { method: 'POST', data, headers })
  assert.equal(second.status(), 409, 'Concurrent restart should be rejected')
  console.log('Confirmed', names[target], 'active, duplicate rejected')
  const response = await completed
  assert.equal(response.status(), 200, 'Recovery was not verified')
  const elapsed = Date.now() - start
  await page.getByText(names[target] + ' restarted and passed its readiness check.', { exact: true })
    .waitFor({ timeout: 65000 })
  const row = page.getByRole('row').filter({ has: page.getByRole('button', { name: label, exact: true }) })
  assert.equal(await row.locator('.pill.ready').count(), 1, 'The success notice must include an updated service row')
  await screenshot(page, 'recovered-' + target)
  await page.getByRole('button', { name: 'Run health check' }).waitFor()
  await page.waitForFunction(() => document.querySelector('button.primary')?.disabled === false)
  const retry = await request(context, endpoint, { method: 'POST', data, headers })
  assert.equal(retry.status(), 200, 'An idempotent retry should replay the completed result')
  const after = await status(context)
  const targetState = after.services.find(s => s.id === target)
  assert.ok(targetState.ready)
  for (const s of before.services) {
    const now = after.services.find(x => x.id === s.id)
    if (s.id !== target) assert.equal(now.since, s.since, 'Another service was interrupted')
    else assert.notEqual(now.since, s.since, 'Service did not actually restart')
  }
  assert.equal(after.events[0].service, target)
  assert.equal(after.events[0].result, 'ok')
  assert.deepEqual(after.events.slice(1), events.slice(0, 24), 'An extra operation ran on retry')
  checkpoint('restart-' + target, { target, elapsed, event: after.events[0], activeConflict: 409 })
  console.log(names[target], 'ready in', elapsed, 'ms, one action across concurrent and repeated requests')
}

if (require.main === module) run(async ({ page }) => {
  const target = process.env.LOCALAI_RESTART
  await loginOps(page)
  try { await restart(page, target) } catch (err) {
    await screenshot(page, 'restart-failure')
    throw err
  }
})

module.exports = { restart, status }
