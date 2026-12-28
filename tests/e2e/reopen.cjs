const { assert, run, screenshot } = require('./client.cjs')
const { loginChat, saved, send, fileHash, checkpoint, reopen } = require('./webui.cjs')

run(async ({ page }) => {
  await loginChat(page)
  const fixture = process.env.LOCALAI_CASE || 'vision-control'
  const { path, file, sha256 } = checkpoint(fixture)
  const { last, messages } = await reopen(page, path)
  assert.equal(last.role, 'assistant')
  assert.ok(Object.keys(messages).length >= 2)
  if (file) {
    assert.ok(JSON.stringify(messages).includes(file), 'Attachment missing from chat')
    assert.equal(await fileHash(page, file), sha256)
  }
  await screenshot(page, 'reopened-' + fixture)
  console.log('Reopened', fixture, 'with saved content')
  if (process.env.LOCALAI_CONTINUE === '1') {
    const prompt = fixture === 'vision-control'
      ? 'What color was the object in my first picture? Give just the color.'
      : 'Look at my very first message in this conversation. What exact label did I give the sign in our imaginary orchard? Quote only that label.'
    const next = await send(page, prompt)
    assert.equal(next.path, path)
    const { last: latest, tools } = await saved(page)
    if (fixture === 'chat') assert.ok(!tools.includes('recall_memories'), 'Unexpected automatic recall on a transcript lookup')
    const answer = latest.content.replace(/<details[\s\S]*?<\/details>/g, '').trim().toLowerCase()
    assert.ok(answer.includes(fixture === 'vision-control' ? 'red' : 'lime-431'),
      'The new answer did not recall the original subject')
    assert.doesNotMatch(answer, /teal-457|mint-416|ruby-278|sage-539/, 'Unrelated memory in the answer')
    console.log('Continued existing conversation')
  }
})
