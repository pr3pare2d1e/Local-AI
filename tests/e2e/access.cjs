const { randomBytes } = require('node:crypto')
const { ai, platform, run, request, assert, loginOps, transport } = require('./client.cjs')
const { loginChat, api } = require('./webui.cjs')

run(async ({ context, page }) => {
  for (const host of ['text.ai.test', 'images.ai.test', 'search.ai.test', 'unknown.invalid']) {
    const endpoint = new URL(transport(ai))
    const result = await context.request.get(endpoint.href, { headers: { host }, maxRedirects: 0 })
    if (ai.startsWith('https:')) assert.ok([400, 403, 404, 421].includes(result.status()))
    else assert.equal(result.status(), 404)
  }
  console.log('Private routes and unknown host rejected on browser listener')
  const sockets = await loginChat(page)
  const cfg = await api(page, '/api/config')
  assert.equal(cfg.features.enable_signup, false)
  assert.equal(cfg.features.enable_web_search_confirmation, true)
  const signup = await request(context, ai + '/api/v1/auths/signup', {
    method: 'POST', headers: { origin: ai },
    data: { name: 'Closed Registration', email: 'closed@localai.test', password: randomBytes(20).toString('hex') }
  })
  assert.equal(signup.status(), 403, 'Registration endpoint did not reject sign-up')
  const models = await api(page, '/api/models')
  assert.deepEqual(models.data.map(m => m.id), ['local-assistant'])
  assert.equal(models.data[0].info.meta.builtinTools.chats, false)
  assert.equal(models.data[0].info.params.function_calling, 'native')
  assert.equal((await request(context, platform + '/api/status')).status(), 401)
  // Send an actual signed-in chat cookie deliberately, beyond the browser's
  // normal host-only behavior, to the independently verified Operations origin.
  const signedIn = await context.cookies(ai)
  assert.ok(signedIn.length)
  const endpoint = new URL('/api/status', transport(platform))
  const host = new URL(platform).host
  const attempt = await context.request.get(endpoint.href, {
    headers: { host, cookie: signedIn.map(c => c.name + '=' + c.value).join('; ') }, maxRedirects: 0
  })
  assert.equal(attempt.status(), 401, 'The chat cookie was accepted for operations')
  const ops = await context.newPage()
  await loginOps(ops)
  assert.ok((await context.cookies(platform)).every(c => c.domain === new URL(platform).hostname))
  assert.ok((await context.cookies(ai)).every(c => c.domain === new URL(ai).hostname))
  assert.ok(sockets.some(s => s.status === 101))
  console.log('Closed sign-up, local model, WebSocket and two independent authenticated sessions verified')
})
