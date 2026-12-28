const { ai, credentials, assert, artifacts, request, recordReply } = require('./client.cjs')
const fs = require('node:fs')
const path = require('node:path')
const sha256 = value => require('node:crypto').createHash('sha256').update(value).digest('hex')
const MAX_WAIT = 1_800_000

async function loginChat(page) {
  const sockets = []
  const devtools = await page.context().newCDPSession(page)
  await devtools.send('Network.enable')
  devtools.on('Network.webSocketCreated', ({ url, requestId }) => {
    if (new URL(url).pathname.startsWith('/ws/socket.io')) sockets.push({ requestId })
  })
  devtools.on('Network.webSocketHandshakeResponseReceived', ({ requestId, response }) => {
    const item = sockets.find(s => s.requestId === requestId)
    if (item) item.status = response.status
  })
  await page.goto(ai, { waitUntil: 'domcontentloaded', timeout: 90000 })
  await page.locator('#email').waitFor({ timeout: 90000 })
  assert.equal(new URL(page.url()).origin, ai)
  const cfg = await api(page, '/api/config')
  assert.equal(cfg.features.enable_signup, false)
  await page.locator('#email').fill('owner@localai.test', { timeout: 90000 })
  await page.locator('#password').fill(credentials.chat)
  await page.locator('button[type=submit]').first().click()
  await page.locator('#chat-input').waitFor({ timeout: 120000 })
  await page
    .getByRole('button', { name: 'Selected model: local-assistant' })
    .first()
    .waitFor({ timeout: 90000 })
  for (const button of [
    'Okay, Let’s Go!',
    "Okay, Let's Go!",
    'Okay, I understand',
    'Got it',
    'Get started',
  ]) {
    const locator = page.getByRole('button', { name: button, exact: true })
    if (await locator.isVisible()) await locator.click()
  }
  return sockets
}

async function api(page, endpoint, body, method = body === undefined ? 'GET' : 'POST') {
  if (!endpoint.startsWith('/api/') || endpoint.includes('..')) throw Error('Expected application route')
  const result = await page.evaluate(
    async ({ endpoint, body, method }) => {
      const response = await fetch(endpoint, {
        method,
        credentials: 'same-origin',
        headers: { 'content-type': 'application/json' },
        body: body === undefined ? undefined : JSON.stringify(body),
      })
      return { status: response.status, data: response.ok ? await response.json() : null }
    },
    { endpoint, body, method }
  )
  assert.ok(
    result.status >= 200 && result.status < 300,
    method + ' ' + endpoint.split('/').slice(0, 4).join('/') + ' ' + result.status
  )
  return result.data
}

async function send(page, prompt, inputId = 'chat-input') {
  assert.match(inputId, /^chat-input(?:-[a-zA-Z0-9-]+)?$/)
  const input = page.locator('#' + inputId)
  // Wait for the editor to finish restoring its draft before typing. A late
  // first mount can otherwise clear the text without ever issuing a request.
  const sendButton = page.locator(
    inputId === 'chat-input' ? '#send-message-button' : '#' + inputId + '-send-message-button'
  )
  for (let tries = 0; tries < 3; tries++) {
    await input.click()
    await input.fill(prompt)
    await page.waitForTimeout(400)
    if ((await input.innerText()).trim() && (await sendButton.isVisible())) break
  }
  const sent = Date.now()
  assert.ok((await input.innerText()).trim(), 'Editor cleared the draft')
  // An old failed turn can still be the current saved message when the
  // composer renders the next placeholder. Bind every check to this request.
  const [completion] = await Promise.all([
    page.waitForRequest(
      req => req.method() === 'POST' && new URL(req.url()).pathname === '/api/chat/completions',
      { timeout: 180000 }
    ),
    sendButton.click({ timeout: 30000 }),
  ])
  const { id: answerId, chat_id: chatId } = completion.postDataJSON()
  assert.match(answerId, /^[a-f0-9-]{36}$/i)
  const conversation =
    typeof chatId === 'string' && /^[a-f0-9-]{36}$/i.test(chatId) ? '/c/' + chatId : undefined
  // Long conversations render a sliding window. A new assistant reply can
  // replace an older element without increasing the number of visible rows.
  const output = page.locator(`#message-${answerId} #response-content-container`)
  await output.waitFor({ state: 'visible', timeout: 180000 })
  console.log('Assistant response started')
  const frames = new Set()
  let first = null
  let nextCheck = sent
  let complete = false
  while (Date.now() - sent < MAX_WAIT) {
    const text = ((await output.allInnerTexts()).at(-1) || '').trim()
    if (text && !/^Thinking|^Processing/.test(text)) {
      first ??= Date.now() - sent
      frames.add(text.length)
    }
    // Tool cards, source badges and copy controls can render before completion.
    // A busy VM can also reconnect its socket mid-reply. Check saved state.
    const current = conversation ?? new URL(page.url()).pathname
    if (Date.now() >= nextCheck && current.startsWith('/c/')) {
      const streaming = await page
        .locator('[id$="stop-response-button"]:visible,button[aria-label="Stop"]:visible')
        .count()
      nextCheck = Date.now() + (streaming ? 15000 : 2000)
      const { last } = await saved(page, current)
      if (last.id !== answerId) {
        nextCheck = Date.now() + 1500
        await page.waitForTimeout(300)
        continue
      }
      if (last.role === 'assistant' && last.error) throw Error('Open WebUI saved a provider error')
      if (last.role === 'assistant' && last.done === true) {
        complete = true
        if (!text || streaming) {
          await page.waitForTimeout(800)
          if (
            !((await output.allInnerTexts()).at(-1) || '').trim() ||
            (await page.locator('[id$="stop-response-button"]:visible').count())
          ) {
            await reopen(page, current)
          }
        }
        break
      }
    }
    await page.waitForTimeout(300)
  }
  assert.ok(complete, 'Response timed out')
  const text = (await output.innerText()).trim()
  const path = conversation ?? new URL(page.url()).pathname
  assert.ok(path.startsWith('/c/'), 'The conversation was not saved')
  const result = { firstMs: first, totalMs: Date.now() - sent, frames: frames.size }
  recordReply(sent, result)
  console.log('Browser reply', JSON.stringify(result))
  return { ...result, text, output, path }
}

async function attach(page, file) {
  const uploaded = page.waitForResponse(
    r => r.request().method() === 'POST' && new URL(r.url()).pathname.startsWith('/api/v1/files/'),
    { timeout: 120000 }
  )
  await page.locator('input[type=file][multiple]').last().setInputFiles(file)
  const res = await uploaded
  assert.ok(res.ok(), 'Upload failed with HTTP ' + res.status())
  return res.json()
}

async function saved(page, pathname = new URL(page.url()).pathname) {
  assert.match(pathname, /^\/c\/[a-f0-9-]+$/i)
  const { chat } = await api(page, '/api/v1/chats/' + pathname.slice(3))
  const { currentId, messages } = chat.history
  const last = messages[currentId]
  return {
    chat,
    messages,
    last,
    tools: (last.output || []).filter(entry => entry.type === 'function_call').map(entry => entry.name),
  }
}

async function reopen(page, pathname) {
  assert.match(pathname, /^\/c\/[a-f0-9-]+$/i)
  await page.goto(ai + pathname, { waitUntil: 'domcontentloaded', timeout: 90000 })
  await page.locator('#chat-input').waitFor({ timeout: 90000 })
  await page.locator('#response-content-container').first().waitFor({ timeout: 90000 })
  return saved(page, pathname)
}

async function fileHash(page, id) {
  assert.match(id, /^[a-f0-9-]+$/i)
  const result = await request(page.context(), ai + '/api/v1/files/' + id + '/content')
  assert.ok(result.ok(), 'The saved attachment did not load')
  return sha256(await result.body())
}

function checkpoint(name, data) {
  assert.ok(artifacts && path.isAbsolute(artifacts), 'Set a private evidence directory')
  assert.match(name, /^[a-z0-9-]{1,60}$/)
  const location = path.join(artifacts, name + '.json')
  if (data) fs.writeFileSync(location, JSON.stringify(data), { mode: 0o600 })
  else return JSON.parse(fs.readFileSync(location, 'utf8'))
}

module.exports = { loginChat, api, send, attach, saved, reopen, fileHash, checkpoint, sha256 }
