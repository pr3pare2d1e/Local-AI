const { assert, run, platform, loginOps, screenshot, request } = require('./client.cjs')

run(async ({ context, page }) => {
  const before = await request(context, platform + '/api/status')
  assert.equal(before.status(), 401)
  await loginOps(page)
  const rows = page.locator('table.services tbody tr')
  const count = await rows.count()
  if (!process.env.LOCALAI_PARTIAL) assert.equal(count, 7)
  console.log('Signed in with', count, 'services')
  await screenshot(page, 'operations-overview')
  const session = await (await request(context, platform + '/api/session')).json()
  const endpoint = platform + '/api/services/searxng/restart'
  const data = { requestId: require('node:crypto').randomUUID() }
  const headers = { origin: platform, 'x-csrf-token': session.csrf }
  const state = async () => (await request(context, platform + '/api/status')).json()
  const earlier = await state()
  for (const [url, options, expected] of [
    [endpoint, { headers: { ...headers, origin: 'http://wrong.invalid' }, data }, 403],
    [endpoint, { headers: { ...headers, origin: platform.replace('platform.', 'ai.') }, data }, 403],
    [endpoint, { headers: { origin: platform }, data }, 403],
    [endpoint.replace('searxng', 'all'), { headers, data }, 400],
    [endpoint.replace('searxng', 'backend'), { headers, data }, 400],
    [endpoint, { headers, data: { ...data, args: ['--help'] } }, 400]
  ]) assert.equal((await request(context, url, { method: 'POST', ...options })).status(), expected)
  const later = await state()
  assert.deepEqual(later.events, earlier.events, 'Unexpected runner action for rejected input')
  assert.deepEqual(later.services.map(s => [s.id, s.since]), earlier.services.map(s => [s.id, s.since]))
  console.log('Wrong origin, missing token, invalid service and extra payload were denied')
  await page.getByRole('button', { name: 'Restart SearXNG' }).click()
  await page.getByRole('dialog').waitFor()
  await page.keyboard.press('Escape')
  await page.getByRole('dialog').waitFor({ state: 'hidden' })
  assert.deepEqual((await state()).events, earlier.events, 'Cancelling the confirmation executed a job')
  await page.setViewportSize({ width: 375, height: 820 })
  assert.ok(await page.evaluate(() => document.body.scrollWidth <= innerWidth))
  await screenshot(page, 'operations-mobile')
  await page.getByRole('button', { name: 'Run health check' }).click()
  await page.locator('.notice').waitFor({ timeout: 60000 })
  console.log('Check:', await page.locator('.notice').innerText())
  await page.getByRole('button', { name: 'Activity' }).click()
  await page.locator('table tbody tr').first().waitFor()
  await page.getByRole('button', { name: 'Sign out' }).click()
  await page.locator('#password').waitFor()
  assert.equal((await request(context, platform + '/api/status')).status(), 401)
  console.log('Keyboard dismissal, narrow layout, activity and sign-out passed')
})
