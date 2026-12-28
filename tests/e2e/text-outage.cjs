// Default: start with working inference, then stop just the lab text service
// at the operator barrier. With LOCALAI_CASE=offline-login, stop it before
// sign-in. Both paths must show the error on the actual new response.
const fs = require('node:fs')
const path = require('node:path')
const { assert, run, screenshot, artifacts } = require('./client.cjs')
const { loginChat, checkpoint, reopen, saved, api } = require('./webui.cjs')

run(async ({ page }) => {
  const fixture = checkpoint('chat')
  const cold = process.env.LOCALAI_CASE === 'offline-login'
  await loginChat(page)
  const previous = await reopen(page, fixture.path)
  assert.ok(Object.values(previous.messages).some(m => m.content?.includes('LIME-431')))
  if (cold) {
    const models = await api(page, '/api/models?refresh=true')
    assert.deepEqual(models.data.map(m => m.id), ['local-assistant'], 'Lost the configured model alias during outage')
  } else {
    const marker = path.join(artifacts, 'test-text-stopped')
    const started = Date.now()
    console.log('Text outage test ready. Stop the disposable text service now.')
    while (!fs.existsSync(marker) || fs.statSync(marker).mtimeMs <= started) {
      if (Date.now() - started > 360000) throw Error('No outage signal')
      await page.waitForTimeout(400)
    }
  }
  await page.locator('#chat-input').fill('What is the sign label?')
  const [attempt] = await Promise.all([
    page.waitForRequest(r => r.method() === 'POST' && new URL(r.url()).pathname === '/api/chat/completions',
      { timeout: 90000 }),
    page.locator('#send-message-button').click()
  ])
  const { id, model } = attempt.postDataJSON()
  assert.match(id, /^[a-f0-9-]{36}$/i)
  assert.ok(!previous.messages[id], 'Expected a new turn')
  assert.equal(model, 'local-assistant')
  const expected = /local text model is unavailable/i
  const message = page.locator('#message-' + id)
  await message.waitFor({ state: 'visible', timeout: 90000 })
  let current
  for (let n = 0; n < 45; n++) {
    current = await saved(page, fixture.path)
    if (current.last.id === id && current.last.error) break
    await page.waitForTimeout(1000)
  }
  assert.equal(current.last.id, id)
  const name = cold ? 'text-offline-login' : 'text-offline'
  if (!expected.test(JSON.stringify(current.last.error || ''))) await screenshot(page, name + '-failure')
  assert.match(JSON.stringify(current.last.error || ''), expected)
  await message.filter({ hasText: expected }).waitFor({ state: 'visible', timeout: 90000 })
  await message.scrollIntoViewIfNeeded()
  assert.ok(current.messages[previous.last.id], 'Original reply missing')
  assert.equal(current.messages[previous.last.id]?.content, previous.last.content, 'Original reply changed')
  await screenshot(page, name)
  console.log('Visible offline error, original conversation preserved')
})
