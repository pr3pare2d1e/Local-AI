// Verify Open WebUI's native chat limits and a deliberately unreadable document.
const { run, assert, screenshot } = require('./client.cjs')
const { loginChat, api } = require('./webui.cjs')

run(async ({ page }) => {
  await loginChat(page)
  const config = await api(page, '/api/config')
  assert.equal(config.file.max_size, 25)
  assert.equal(config.file.max_count, 30)
  const uploads = []
  page.on('request', req => {
    if (req.method() === 'POST' && new URL(req.url()).pathname === '/api/v1/files/') uploads.push(req)
  })
  const chooser = page.locator('input[type=file][multiple]').last()
  await chooser.setInputFiles(Array.from({ length: 31 }, (_, i) => ({
    name: 'sample-' + i + '.txt', mimeType: 'text/plain', buffer: Buffer.from('test')
  })))
  await page.getByText(/maximum of 30 file/).last().waitFor()
  await chooser.evaluate(input => {
    const data = new DataTransfer()
    data.items.add(new File([new Uint8Array(25 * 1024 * 1024 + 1)], 'too-big.txt', { type: 'text/plain' }))
    input.files = data.files
    input.dispatchEvent(new Event('change', { bubbles: true }))
  })
  await page.getByText(/not exceed 25 MB/).last().waitFor()
  assert.equal(uploads.length, 0)
  await screenshot(page, 'chat-limits')
  console.log('Chat blocked 31 files and a file one byte over 25 MiB without sending them')
  const result = await page.evaluate(async () => {
    const form = new FormData()
    form.append('file', new File(['%PDF-1.4\n'], 'unreadable.pdf', { type: 'application/pdf' }))
    const r = await fetch('/api/v1/files/?process=true&process_in_background=false', { method: 'POST', body: form })
    const item = await r.json()
    const outcome = { code: r.status, status: item.data?.status }
    if (r.ok && item.filename === 'unreadable.pdf' && item.data?.status === 'failed' && /^[a-f0-9-]{36}$/.test(item.id)) {
      outcome.cleaned = (await fetch('/api/v1/files/' + item.id, { method: 'DELETE' })).ok
    }
    return outcome
  })
  console.log('Unreadable PDF', result)
  assert.ok(result.code === 400 || result.status === 'failed', 'Unexpected unreadable PDF outcome')
})
