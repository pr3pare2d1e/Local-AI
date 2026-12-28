const { assert, run, screenshot, ai, platform, recordReply } = require('./client.cjs')
const { loginChat, api, send, checkpoint, saved } = require('./webui.cjs')

// Use this branch only on a new account being handed over. A temporary
// conversation has no saved message ID to look up through the history API.
async function temporaryReply(page, sockets) {
  let blocked = false
  let submitted = 0
  await page.route('**/api/**', async route => {
    const request = route.request()
    const { origin, pathname } = new URL(request.url())
    if (!['GET', 'HEAD'].includes(request.method())) {
      if (pathname === '/api/chat/completions') {
        const body = request.postDataJSON()
        if (origin === ai && request.method() === 'POST' && submitted === 0 &&
            body.model === 'local-assistant' && body.stream === true &&
            /^temporary:[^:]+/.test(body.chat_id) && !body.features?.web_search &&
            !body.features?.image_generation && !body.files?.length) {
          submitted++
          return route.continue()
        }
      } else if (!/^\/api\/v1\/(?:chats|folders|memories|files|knowledge)(?:\/|$)/.test(pathname)) {
        return route.continue()
      }
      blocked = true
      return route.abort('blockedbyclient')
    }
    return route.continue()
  })
  const toggle = page.locator('#temporary-chat-button')
  await toggle.click()
  await page.locator('#temporary-chat-button[aria-pressed=true]').waitFor()
  const input = page.locator('#chat-input')
  await input.fill('List the capitals of Japan, Italy, the United Kingdom and France. Use one line per country.')
  const button = page.locator('#send-message-button')
  await button.waitFor()
  assert.equal(await toggle.getAttribute('aria-pressed'), 'true')
  const started = Date.now()
  const [req] = await Promise.all([
    page.waitForRequest(r => r.method() === 'POST' && new URL(r.url()).pathname === '/api/chat/completions'),
    button.click()
  ])
  const { id, chat_id: chat } = req.postDataJSON()
  assert.match(chat, /^temporary:[^:]+/)
  assert.match(id, /^[0-9a-f-]{36}$/i)
  // The toggle disappears after submission. Verify the response on this
  // exact temporary turn, and never request a saved conversation to poll it.
  const output = page.locator(`#message-${id} #response-content-container`)
  await output.waitFor({ timeout: 180000 })
  const frames = new Set()
  let firstMs = null
  while (Date.now() - started < 240000) {
    const answer = (await output.innerText()).trim().toLowerCase()
    if (answer && !/^(thinking|processing)/.test(answer)) {
      firstMs ??= Date.now() - started
      frames.add(answer)
    }
    if (['tokyo', 'rome', 'paris', 'london'].every(city => answer.includes(city)) &&
        !await page.locator('[id$="stop-response-button"]:visible').count()) {
      assert.equal(submitted, 1)
      assert.equal(blocked, false)
      assert.ok(!new URL(page.url()).pathname.startsWith('/c/'))
      assert.ok(sockets.some(socket => socket.status === 101))
      assert.ok(frames.size > 1, 'No incremental response observed')
      const timing = { firstMs, totalMs: Date.now() - started, frames: frames.size }
      recordReply(started, timing)
      console.log('Temporary chat streamed all four cities without a history write', timing)
      return
    }
    await page.waitForTimeout(125)
  }
  assert.fail('Missing expected answer in the temporary chat')
}

run(async ({ context, page }) => {
  const variant = process.env.LOCALAI_CASE || ''
  assert.ok(['', 'temporary'].includes(variant), 'Unknown chat test')
  const sockets = await loginChat(page)
  const models = await api(page, '/api/models')
  assert.deepEqual(models.data.map(m => m.id), ['local-assistant'])
  const model = models.data[0]
  assert.equal(model.info.meta.builtinTools.chats, false)
  assert.equal(model.info.meta.capabilities.file_context, true)
  const ops = await context.newPage()
  assert.equal((await ops.goto(platform + '/api/status')).status(), 401)
  await ops.close()
  console.log('Single local model, disabled registration and separate operations session verified')
  if (variant === 'temporary') return temporaryReply(page, sockets)
  const reply = await send(page, 'Our imaginary orchard has a sign labelled LIME-431. Copy its label exactly, then list three fruit names on separate lines.')
  assert.ok(reply.text.includes('LIME-431'), 'First reply did not include the synthetic identifier')
  assert.ok(reply.frames > 1, 'No incremental response observed')
  assert.ok(sockets.some(s => s.status === 101), 'No Socket.IO upgrade')
  checkpoint('chat', { path: reply.path })
  await page.goto(ai + reply.path)
  await page.getByText('LIME-431', { exact: false }).first().waitFor({ timeout: 60000 })
  const next = await send(page, 'What was the label on the sign? Answer with just that label.')
  assert.ok(next.text.includes('LIME-431'), 'Missing earlier chat fact')
  assert.ok(!(await saved(page)).tools.some(t => ['search_web', 'fetch_url', 'search_chats'].includes(t)))
  await screenshot(page, 'saved-chat')
  console.log('Stream, 101 upgrade, reopen and follow-up passed')
})
