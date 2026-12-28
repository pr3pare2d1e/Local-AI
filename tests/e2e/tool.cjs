const { assert, run, screenshot } = require('./client.cjs')
const { loginChat, saved, send } = require('./webui.cjs')

run(async ({ page }) => {
  await loginChat(page)
  const start = Date.now()
  await send(page, 'Call get_current_timestamp now without any adjustments. Give only the current Unix timestamp from its result.')
  const { last, tools } = await saved(page)
  console.log('Executed tools', tools.join(', '))
  assert.deepEqual(tools.filter(t => t !== 'recall_memories'), ['get_current_timestamp'])
  assert.ok(last.output.some(item => item.type === 'function_call_output'
    && JSON.stringify(item.output).includes('current_timestamp')), 'Tool result missing')
  const values = last.content.match(/\b[0-9]{10}\b/g) || []
  assert.ok(values.some(n => n * 1000 >= start - 30000 && n * 1000 <= Date.now() + 30000),
    'The reply did not contain a current timestamp')
  await screenshot(page, 'native-tool')
  console.log('Native tool and timestamp verified')
})
