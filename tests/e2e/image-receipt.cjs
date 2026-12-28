// Check a specific synthetic result after a browser timeout. Never send a new prompt.
const { assert, run, screenshot } = require('./client.cjs')
const { loginChat, reopen } = require('./webui.cjs')
const { inspect } = require('./images.cjs')

const path = process.env.LOCALAI_RECEIPT_CHAT
const expected = process.env.LOCALAI_RECEIPT_SHA
assert.match(path, /^\/c\/[a-f0-9-]{36}$/)
assert.match(expected, /^[a-f0-9]{64}$/)
run(async ({ page }) => {
  await loginChat(page)
  const record = await reopen(page, path)
  assert.ok(record.last.done === true && !record.last.error)
  const result = await inspect(page, record)
  assert.ok(result.sha256 === expected, 'The downloaded image differs from the exact job output')
  await screenshot(page, 'recovered-image-receipt')
  console.log('Reopened the original saved result without submitting another job')
})
