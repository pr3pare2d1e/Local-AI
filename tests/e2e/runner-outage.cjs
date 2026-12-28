// Stop and start only the dedicated lab's runner at the two console messages.
const { assert, run, loginOps, platform, request, screenshot } = require('./client.cjs')
const { status } = require('./restart.cjs')

run(async ({ page, context }) => {
  await loginOps(page)
  const before = await status(context)
  assert.equal(before.services.length, 7)
  const api = (path, options) => request(context, platform + '/api/' + path, options)
  const token = (await (await api('session')).json()).csrf
  const check = page.getByRole('button', { name: 'Run health check' })
  const restart = page.locator('button.recover')
  assert.equal(await restart.count(), 4)
  console.log('Connected. Stop the lab runner now.')
  await page.getByRole('heading', { name: 'Monitoring unavailable' }).waitFor({ timeout: 240000 })
  assert.ok(await check.isDisabled())
  assert.equal(await page.locator('button.recover:disabled').count(), 4)
  assert.equal(await page.locator('table.services .pill.stale').count(), 7)
  assert.equal((await api('health/live')).status(), 200)
  assert.equal((await api('health/ready')).status(), 503)
  assert.equal((await api('status')).status(), 503)
  const failure = await api('check', { method: 'POST', data: {}, headers: {
    origin: platform, 'x-csrf-token': token
  } })
  assert.equal(failure.status(), 503)
  await screenshot(page, 'runner-disconnected')
  console.log('Stale services, controls disabled, liveness 200, readiness and check 503. Start the lab runner now.')
  await page.waitForFunction(() => document.querySelector('button.primary')?.disabled === false,
    undefined, { timeout: 240000 })
  assert.equal((await api('health/ready')).status(), 200)
  const after = await status(context)
  assert.deepEqual(after.events, before.events)
  assert.deepEqual(after.services.map(s => [s.id, s.since]), before.services.map(s => [s.id, s.since]))
  await screenshot(page, 'runner-reconnected')
  console.log('Recovery controls available again. No action ran while the runner was stopped.')
})
