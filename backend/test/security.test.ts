import { test } from 'node:test'
import { strict as assert } from 'node:assert'
import { randomUUID, scryptSync } from 'node:crypto'
import { createServer } from '../src/server.js'
import type { Command, Runner } from '../src/runner.js'

const origin = 'http://platform.localhost'
const headers = { origin, host: 'platform.localhost' }
const password = 'a synthetic passphrase'
const salt = Buffer.alloc(16, 7)
const key = scryptSync(password, salt, 64, { N: 32768, r: 8, p: 1, maxmem: 64 * 1024 * 1024 })
const passwordHash = 'scrypt:32768:8:1:' + salt.toString('base64') + ':' + key.toString('base64')

async function authorized(run: Runner) {
  let time = 1_000_000
  const app = createServer({ origin, passwordHash, run, clock: () => time })
  const response = await app.inject({ method: 'POST', url: '/session', headers, payload: { password } })
  assert.equal(response.statusCode, 200)
  const cookie = String(response.headers['set-cookie'])
  assert.match(cookie, /HttpOnly; Secure; SameSite=Strict/)
  assert.doesNotMatch(cookie, /Domain=/)
  return {
    app,
    auth: { ...headers, cookie: cookie.split(';')[0]!, 'x-csrf-token': response.json().csrf },
    expire: () => {
      time += 3_600_001
    },
  }
}

test('refuses cross-site and unauthenticated requests before invoking the runner', async t => {
  const calls: Command[] = []
  const { app, auth, expire } = await authorized(async cmd => {
    calls.push(cmd)
    return { ok: true }
  })
  t.after(() => app.close())
  const req = {
    method: 'POST' as const,
    url: '/services/searxng/restart',
    payload: { requestId: randomUUID() },
  }
  for (const override of [
    { origin: 'http://ai.localhost' },
    { 'x-csrf-token': '' },
    { host: 'other.invalid' },
  ]) {
    assert.equal((await app.inject({ ...req, headers: { ...auth, ...override } })).statusCode, 403)
  }
  assert.equal(
    (await app.inject({ ...req, headers: { ...auth, cookie: 'token=chat' } })).statusCode,
    401
  )
  assert.equal(
    (await app.inject({ ...req, headers: auth, url: '/services/all/restart' })).statusCode,
    400
  )
  assert.equal(
    (await app.inject({ ...req, headers: auth, payload: { ...req.payload, command: 'deploy' } }))
      .statusCode,
    400
  )
  expire()
  assert.equal((await app.inject({ ...req, headers: auth })).statusCode, 401)
  assert.deepEqual(calls, [])
})

test('bounds sign-in attempts and hides the stored credential', async t => {
  const app = createServer({ origin, passwordHash, run: async () => ({ ok: true }) })
  t.after(() => app.close())
  for (let n = 0; n < 6; n++) {
    const out = await app.inject({
      method: 'POST',
      url: '/session',
      headers,
      payload: { password: 'incorrect' },
    })
    assert.equal(out.statusCode, n === 5 ? 429 : 401)
    assert(!out.body.includes(passwordHash))
  }
})

test('runner outage and logout do not expose backend details', async t => {
  const { app, auth } = await authorized(async () => ({ ok: false, error: 'unavailable' }))
  t.after(() => app.close())
  assert.equal((await app.inject({ url: '/health/live' })).statusCode, 200)
  assert.equal((await app.inject({ url: '/health/ready' })).statusCode, 503)
  assert.equal((await app.inject({ url: '/status', headers: auth })).statusCode, 503)
  assert.equal((await app.inject({ url: '/session', method: 'DELETE', headers: auth })).statusCode, 204)
  assert.equal((await app.inject({ url: '/status', headers: auth })).statusCode, 401)
})

test('submits a single recovery operation and rejects concurrent requests', async t => {
  let release!: () => void
  let started!: () => void
  const entered = new Promise<void>(resolve => {
    started = resolve
  })
  const wait = new Promise<void>(resolve => {
    release = resolve
  })
  const calls: Command[] = []
  const { app, auth } = await authorized(async cmd => {
    calls.push(cmd)
    started()
    await wait
    return { ok: true }
  })
  t.after(() => app.close())
  const payload = { requestId: randomUUID() }
  const req = { method: 'POST' as const, url: '/services/comfyui/restart', headers: auth, payload }
  const response = app.inject(req).then(r => r.statusCode)
  await entered
  assert.equal((await app.inject(req)).statusCode, 409)
  release()
  assert.equal(await response, 200)
  assert.deepEqual(calls, [{ op: 'restart', service: 'comfyui', ...payload }])
})

test('selection requires an operator session, origin, CSRF and exactly one approved role and destination', async t => {
  const calls: Command[] = []
  const { app, auth, expire } = await authorized(async command => {
    calls.push(command)
    return { ok: true }
  })
  t.after(() => app.close())
  const payload = { requestId: randomUUID(), revision: 'a'.repeat(64), destination: 'gpu' }
  const req = { method: 'POST' as const, url: '/processors/llama-cpp/select', payload, headers: auth }
  for (const change of [{ origin: 'http://ai.localhost' }, { 'x-csrf-token': '' }]) {
    assert.equal((await app.inject({ ...req, headers: { ...auth, ...change } })).statusCode, 403)
  }
  for (const role of ['all', 'open-webui', 'searxng', 'backend']) {
    assert.equal((await app.inject({ ...req, url: '/processors/' + role + '/select' })).statusCode, 400)
  }
  for (const change of [
    { destination: 'cuda' },
    { revision: 'old' },
    { requestId: 'invalid' },
    { device: 'GPU-0' },
    { url: 'https://localhost' },
    { command: 'deploy' },
    { revision: null },
  ]) {
    assert.equal((await app.inject({ ...req, payload: { ...payload, ...change } })).statusCode, 400)
  }
  assert.deepEqual(calls, [])
  assert.equal((await app.inject(req)).statusCode, 200)
  assert.deepEqual(calls, [{ op: 'select', service: 'llama-cpp', ...payload }])
  expire()
  assert.equal((await app.inject(req)).statusCode, 401)
  assert.equal(calls.length, 1)
})

test('an offline worker can be switched to CPU and stale confirmations are denied', async t => {
  const calls: Command[] = []
  const { app, auth } = await authorized(async command => {
    calls.push(command)
    return command.op === 'select' && command.revision === 'a'.repeat(64)
      ? { ok: true }
      : { ok: false, error: 'denied' }
  })
  t.after(() => app.close())
  const payload = { requestId: randomUUID(), revision: 'a'.repeat(64), destination: 'cpu' }
  const req = { method: 'POST' as const, url: '/processors/comfyui/select', headers: auth, payload }
  assert.equal((await app.inject(req)).statusCode, 200)
  assert.deepEqual(calls, [{ op: 'select', service: 'comfyui', ...payload }])
  assert.equal(
    (await app.inject({ ...req, payload: { ...payload, revision: 'b'.repeat(64) } })).statusCode,
    403
  )
})
