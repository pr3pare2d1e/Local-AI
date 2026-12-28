// Start one chat, then confirm a real ComfyUI restart while the chat is running.
const { assert, run, loginOps, screenshot } = require('./client.cjs')
const { loginChat, send, saved, checkpoint } = require('./webui.cjs')
const { restart } = require('./restart.cjs')

run(async ({ page, context }) => {
  const ops = await context.newPage()
  await loginChat(page)
  await loginOps(ops)
  let completed = 0
  const launched = page.waitForRequest(r => r.method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/chat/completions'), { timeout: 90000 })
  const reply = send(page, 'What is 14 multiplied by 3? Give the answer in digits followed by a one sentence explanation.')
    .then(value => { completed = Date.now(); return value })
  const recovery = (async () => {
    await launched
    const issued = ops.waitForRequest(r => new URL(r.url()).pathname === '/api/services/comfyui/restart',
      { timeout: 90000 }).then(() => Date.now())
    await restart(ops, 'comfyui')
    return issued
  })()
  const both = await Promise.allSettled([reply, recovery])
  if (both[0].status === 'rejected' || both[1].status === 'rejected') {
    await screenshot(ops, 'continuity-ops-failure')
    throw both.find(v => v.status === 'rejected').reason
  }
  const result = both[0].value
  assert.ok(both[1].value < completed, 'Restart did not overlap with the active reply')
  const record = await saved(page, result.path)
  assert.ok(record.last.done && !record.last.error && /\b42\b/.test(record.last.content))
  assert.deepEqual(record.tools.filter(t => t !== 'recall_memories'), [])
  await screenshot(page, 'continuity')
  checkpoint('continuity', { path: result.path, totalMs: result.totalMs, overlapMs: completed - both[1].value })
  console.log('Text chat completed during the recovery exercise')
})
