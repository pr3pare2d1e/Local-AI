// A real, one-hour server-side expiry. Retain only a session cookie in memory.
// Do not change either clock or reload the backend while this check is running.
const { assert, run, loginOps, platform, request, transport } = require('./client.cjs')
const { status } = require('./restart.cjs')
const { setTimeout: wait } = require('node:timers/promises')

run(async ({ page, context }) => {
  await loginOps(page)
  const snapshot = await status(context)
  const first = snapshot.services.find(s => s.id === 'backend')
  assert.ok(first?.since)
  const session = await (await request(context, platform + '/api/session')).json()
  const token = (await context.cookies(platform)).find(c => c.name === '__Host-localai-ops')
  assert.ok(token?.httpOnly && token?.secure && token?.sameSite === 'Strict')
  const headers = { cookie: token.name + '=' + token.value, host: new URL(platform).host,
    origin: platform, 'x-csrf-token': session.csrf }
  const url = transport(platform) + '/api/'
  const opts = { headers, maxRedirects: 0, timeout: 30000 }
  assert.equal((await context.request.get(url + 'session', opts)).status(), 200)
  await page.close()
  const remaining = session.expires - Date.now()
  assert.ok(remaining > 3400000 && remaining <= 3650000)
  console.log('Valid operator session, measuring full expiry', first.since)
  await wait(remaining + 5000)
  assert.equal((await context.request.get(url + 'session', opts)).status(), 401)
  assert.equal((await context.request.post(url + 'check', { ...opts, data: {} })).status(), 401)
  const next = await context.newPage()
  await loginOps(next)
  const last = (await status(context)).services.find(s => s.id === 'backend')
  assert.equal(last.since, first.since, 'Backend restarted during the expiry test')
  console.log('Expired session and action rejected, backend uptime unchanged, fresh login passed')
})
