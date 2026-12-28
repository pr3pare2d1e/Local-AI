const { ai, assert, run, screenshot, request } = require('./client.cjs')
const { api, loginChat, send, saved, checkpoint, reopen } = require('./webui.cjs')

function toolResults(last, name, status = 'completed') {
  const calls = last.output.filter(x => x.type === 'function_call' && x.name === name)
  return calls.map(call => {
    const args = typeof call.arguments === 'string' ? JSON.parse(call.arguments) : call.arguments
    const output = last.output.find(x => x.type === 'function_call_output' && x.call_id === call.call_id)
    assert.equal(call.status, status, 'Unexpected call status for ' + name)
    assert.equal(output?.status, status, 'Unexpected result status for ' + name)
    return { args, text: output.output.map(entry => entry.text || '').join('\n') }
  })
}

const canonical = value => new URL(value).href.split(/[?#]/)[0].replace(/\/$/, '')

function verifyCitation(last, url) {
  const searches = toolResults(last, 'search_web')
  const fetched = toolResults(last, 'fetch_url')
  assert.ok(searches.some(r => r.text.includes('Ubuntu Server')), 'Search results missing')
  const document = fetched.find(r => canonical(r.args.url) === canonical(url) &&
    /Ubuntu\s+Server/i.test(r.text) && r.text.trim().length > 500)
  assert.ok(document, 'Cited page content was not fetched')
  const answer = last.content.replace(/<details[\s\S]*?<\/details>/g, '')
  assert.match(answer, /Ubuntu/i)
  const topics = [/install/i, /network/i, /configur/i, /administr/i, /secur/i, /tutorial/i, /manag/i]
  const matches = topics.filter(topic => topic.test(document.text) && topic.test(answer))
  assert.ok(matches.length, 'No supporting topic in the fetched document')
  console.log('Documentation topics supported in the fetched source', matches.length)
  for (const { args } of searches) assert.doesNotMatch(args.query, /TEAL-457|MINT-416|RUBY-278|SAGE-539/)
}

async function setting(page, expected, change = false) {
  // Pinned WebUI hides the optional composer badges in a default owner profile.
  // The menu checkbox exposes the actual per-chat state in either layout.
  await page.locator('#input-menu-button').click()
  const control = page.getByRole('menuitemcheckbox', { name: 'Web Search', exact: true })
  await control.waitFor()
  assert.equal(await control.getAttribute('aria-checked'), String(expected))
  if (change) {
    await control.click()
    if (!expected) return
    assert.equal(await control.getAttribute('aria-checked'), 'false')
  }
  await page.locator('#chat-input').click()
  await control.waitFor({ state: 'hidden' })
}

async function toggle(page, choice) {
  await setting(page, false, true)
  await page.getByText('Use Web Search?', { exact: true }).waitFor()
  await page.getByRole('button', { name: choice, exact: true }).click()
  await page.getByText('Use Web Search?', { exact: true }).waitFor({ state: 'hidden' })
  await setting(page, choice === 'Continue')
}

async function otherTab(context) {
  const tab = await context.newPage()
  await tab.goto(ai, { waitUntil: 'domcontentloaded', timeout: 90000 })
  await tab.locator('#chat-input').waitFor({ timeout: 90000 })
  await setting(tab, false)
  return tab
}

async function chat(page, prompt, enabled) {
  let flag
  function inspect(req) {
    if (req.method() !== 'POST' || !req.url().startsWith(ai + '/api/')) return
    if (!req.headers()['content-type']?.startsWith('application/json')) return
    try {
      const payload = req.postDataJSON()
      if (payload?.features && 'web_search' in payload.features) flag = payload.features.web_search
    } catch {}
  }
  page.on('request', inspect)
  const result = await send(page, prompt)
  page.off('request', inspect)
  assert.equal(flag, enabled, 'Unexpected per-message search setting')
  const record = await saved(page)
  console.log('Web enabled', flag, 'Tools', record.tools.join(', ') || 'none')
  if (!enabled) assert.ok(!record.tools.some(n => ['search_web', 'fetch_url'].includes(n)))
  return { ...result, ...record }
}

run(async ({ page, context }) => {
  const mode = process.env.LOCALAI_WEB || 'off'
  await loginChat(page)
  const cfg = await api(page, '/api/config')
  assert.equal(cfg.features.enable_web_search_confirmation, true)
  await setting(page, false)
  if (mode === 'review') {
    const proof = checkpoint('web')
    const record = await reopen(page, proof.path)
    verifyCitation(record.last, proof.citation)
    console.log('Stored tool results include the cited public page, with no synthetic memory labels in queries')
    return
  }
  if (mode === 'off') {
    await toggle(page, 'Cancel')
    await toggle(page, 'Continue')
    await setting(page, true, true)
    await setting(page, false)
    const tab = await otherTab(context)
    await chat(page, 'If you have web search, look up Ubuntu Server documentation. Otherwise say offline.', false)
    await chat(tab, 'What is six plus four? Just give the number.', false)
    console.log('New, cancelled, disabled and second-tab chats stayed local')
    return
  }
  if (mode === 'guard') {
    await toggle(page, 'Continue')
    // Exercise the application's own loopback only. Never point these checks at LAN devices.
    const local = 'http://127.0.0.1:8080/ready'
    // Verify the session and endpoint against a real public page first.
    // A denied session or unreachable redirect service cannot pass this check.
    const read = url => request(context, ai + '/api/v1/retrieval/process/web?process=false', {
      method: 'POST', data: { url }, headers: { origin: ai }
    })
    const control = await read('https://ubuntu.com/server/docs/')
    assert.equal(control.status(), 200, 'Public control unavailable')
    const pageText = (await control.json()).content
    assert.match(pageText, /Ubuntu Server documentation/i, 'Expected the real documentation content')
    assert.ok(pageText.length > 500, 'The canonical page must contain more than a title')
    const result = await read(local)
    assert.equal(result.status(), 400, 'Local target was not rejected')
    console.log('Public document received, direct local target rejected. Check redirects separately in the isolated image.')
    return
  }
  assert.ok(['live', 'outage'].includes(mode))
  await toggle(page, 'Continue')
  const second = await otherTab(context)
  await setting(page, true)
  const record = await chat(page, 'Search the web for Ubuntu Server documentation. Read the official Ubuntu Server documentation page. What is it for? Cite the official page as a clickable URL.', true)
  await screenshot(page, 'web-' + mode)
  checkpoint('web-attempt-' + mode, { path: record.path, tools: record.tools })
  assert.ok(record.tools.includes('search_web'), 'The model did not use the search tool')
  if (mode === 'outage') {
    const failures = toolResults(record.last, 'search_web', 'failed')
    assert.equal(failures.length, 1)
    assert.match(failures[0].text, /Web search is unavailable/)
    assert.ok(!record.tools.includes('fetch_url'), 'Unexpected fallback page request')
    assert.match(record.text, /error|fail|unable|unavailable|cannot|could not|can't|issue/i)
    const local = await chat(second, 'What is six times seven? Give the number.', false)
    assert.match(local.text, /42/)
  } else {
    assert.ok(record.tools.includes('fetch_url'), 'Missing public page fetch')
    const links = await record.output.locator('a[href]').evaluateAll(as => as.map(a => a.href))
    const read = toolResults(record.last, 'fetch_url').map(r => canonical(r.args.url))
    const url = links.find(link => /^https:\/\/(?:[a-z0-9-]+\.)*ubuntu\.com\/.*(?:server|docs)/i.test(link) &&
      read.includes(canonical(link)))
    assert.ok(url, 'No supporting Ubuntu citation rendered')
    verifyCitation(record.last, url)
    await setting(second, false)
    checkpoint('web', { path: record.path, citation: url.split(/[?#]/)[0] })
    console.log('Official page', url.split(/[?#]/)[0])
  }
})
