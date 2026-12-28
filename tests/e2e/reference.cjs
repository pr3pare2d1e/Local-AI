const { ai, assert, run, screenshot } = require('./client.cjs')
const { api, loginChat, send, saved, checkpoint } = require('./webui.cjs')

async function reference(page) {
  const test = checkpoint('chat')
  const original = await api(page, '/api/v1/chats/' + test.path.slice(3))
  const models = await api(page, '/api/models')
  assert.deepEqual(
    models.data.map(m => m.id),
    ['local-assistant']
  )
  assert.equal(models.data[0].info.meta.builtinTools.chats, false)
  assert.equal(models.data[0].info.meta.capabilities.memory, true)
  const question =
    'What label did I put on the sign in my imaginary orchard? If no transcript is provided, say UNKNOWN.'
  const before = await send(page, question)
  const prior = await saved(page, before.path)
  assert.ok(!JSON.stringify(prior.last).includes('LIME-431'), 'Found a fact before selection')
  assert.deepEqual(prior.tools, [], 'Transcript lookup should not call memory or search')
  assert.match(before.text, /\bUNKNOWN\b/i, 'Missing transcript should be acknowledged')
  assert.doesNotMatch(before.text, /[A-Z]+-\d{3}/i, 'An unrelated code was guessed before selection')
  assert.equal((prior.last.sources || []).length, 0)
  await screenshot(page, 'reference-none')
  console.log('No transcript, source, or chat search before selection')
  await page.goto(ai, { waitUntil: 'domcontentloaded' })
  await page.locator('#chat-input').waitFor({ timeout: 90000 })
  await page.locator('#input-menu-button').click()
  await page.getByRole('menuitem', { name: 'Attachments' }).first().click()
  await page.getByText('Reference Chats', { exact: true }).last().click()
  const field = page.getByPlaceholder('Search Chats').last()
  await field.fill('LIME-431')
  const choice = page.locator('button[data-selected]').filter({ hasText: original.title })
  await choice.first().waitFor({ timeout: 90000 })
  assert.equal(await choice.count(), 1, 'Ambiguous synthetic chat title')
  await choice.first().click()
  await page.keyboard.press('Escape')
  const after = await send(page, question)
  const record = await saved(page, after.path)
  await screenshot(page, 'reference-explicit')
  checkpoint('reference', { path: after.path, source: test.path })
  assert.deepEqual(record.tools, [], 'The selected transcript should provide the answer directly')
  const attached = [
    record.chat.files || [],
    ...Object.values(record.messages)
      .filter(m => m.role === 'user')
      .map(m => m.files || []),
  ].flat()
  assert.ok(
    attached.some(f => f.type === 'chat' && f.id === original.id),
    'Wrong reference selected'
  )
  assert.ok(
    JSON.stringify(record.last.sources).includes('LIME-431'),
    'Referenced transcript did not preload'
  )
  assert.match(after.text, /LIME-431/i, 'Answer missed selected transcript')
  assert.doesNotMatch(after.text, /TEAL-457|MINT-416|RUBY-278|SAGE-539/, 'Unrelated answer')
  console.log('Only the explicitly selected transcript supplied the orchard label')
}

async function compare(page) {
  assert.ok(checkpoint('projects').changed, 'Complete the memory edit scenario first')
  const start = await send(page, 'For this chat only, a parcel has code ORBIT-612. What is its code?')
  assert.match(start.text, /ORBIT-612/i)
  assert.deepEqual((await saved(page)).tools, [])
  const both = await send(
    page,
    'What is the parcel code in my first message and what is my saved notebook preference? Give both codes.'
  )
  assert.equal(both.path, start.path)
  const recalled = await saved(page)
  assert.deepEqual(recalled.tools, ['recall_memories'])
  assert.match(both.text, /ORBIT-612/i)
  assert.match(both.text, /TEAL-457/i)
  assert.doesNotMatch(both.text, /RUBY-278|SAGE-539|MINT-416|VIOLET-876/)
  const single = await send(
    page,
    'Look at my first message. What is the parcel code? Reply with just that code.'
  )
  assert.equal(single.path, start.path)
  assert.deepEqual((await saved(page)).tools, [])
  assert.match(single.text, /ORBIT-612/i)
  assert.doesNotMatch(single.text, /TEAL-457|MINT-416|RUBY-278|SAGE-539/)
  await screenshot(page, 'context-scope')
  console.log('Conversation, combined recall and conversation again preserved the right sources')
}

async function written(page) {
  // Use a single unique preference and delete just the synthetic addition after checking it.
  const endpoint = '/api/v1/memories/'
  const before = await api(page, endpoint)
  const value = 'PINE-' + Date.now().toString().slice(-5)
  const result = await send(
    page,
    'Please remember my favorite sketchbook code is ' +
      value +
      '. Use update_memory to add this fact, then say OK.'
  )
  const record = await saved(page, result.path)
  await screenshot(page, 'memory-add')
  assert.deepEqual(
    record.tools.filter(t => t !== 'recall_memories'),
    ['update_memory']
  )
  const after = await api(page, endpoint)
  const addition = after.filter(r => before.every(b => b.id !== r.id))
  assert.equal(addition.length, 1)
  assert.ok(addition[0].content.includes(value))
  for (const prior of before) assert.equal(after.find(m => m.id === prior.id)?.content, prior.content)
  assert.equal(await api(page, endpoint + addition[0].id, undefined, 'DELETE'), true)
  assert.equal((await api(page, endpoint)).length, before.length)
  console.log('A direct request made one memory and left prior entries intact')
}

if (require.main === module)
  run(async ({ page }) => {
    await loginChat(page)
    try {
      if (process.env.LOCALAI_CONTEXT_COMPARE === '1') await compare(page)
      else if (process.env.LOCALAI_MEMORY_WRITE === '1') await written(page)
      else await reference(page)
    } catch (err) {
      await screenshot(page, 'reference-failure')
      throw err
    }
  })
