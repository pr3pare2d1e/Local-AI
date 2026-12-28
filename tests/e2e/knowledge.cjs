// Use one disposable collection per local root. All edits are confined to a new test directory.
const path = require('node:path')
const fs = require('node:fs')
const { create } = require('../fixtures/create.cjs')
const { ai, assert, run, screenshot, artifacts } = require('./client.cjs')
const { api, loginChat, checkpoint, fileHash, sha256 } = require('./webui.cjs')

async function files(page, id) {
  return (await api(page, '/api/v1/knowledge/' + id + '/files?page=1')).items
}

async function processed(page, id, count) {
  const deadline = Date.now() + 360000
  while (Date.now() < deadline) {
    const rows = await files(page, id)
    if (rows.length === count) {
      const failed = await api(page, '/api/v1/knowledge/' + id + '/files/failed')
      assert.equal(failed.length, 0, 'Extraction failed')
      const pending = await api(page, '/api/v1/knowledge/' + id + '/files/pending')
      if (pending.length === 0) return rows
    }
    await page.waitForTimeout(2500)
  }
  throw Error('File processing timed out')
}

async function directory(page, collection, root, sync = false, failure = false) {
  await page.goto(ai + '/workspace/knowledge/' + collection.id, {
    timeout: 90000,
    waitUntil: 'domcontentloaded',
  })
  await page.getByRole('button', { name: 'Add Content' }).first().click({ timeout: 90000 })
  const chooser = page.waitForEvent('filechooser', { timeout: 30000 })
  await page
    .getByText(sync ? 'Sync directory' : 'Upload directory', { exact: true })
    .last()
    .click()
  const selected = await chooser
  assert.equal(await selected.element().evaluate(input => input.webkitdirectory), true)
  await selected.setFiles(root)
  if (sync) await page.getByRole('button', { name: 'Confirm', exact: true }).last().click()
  const success = sync ? /Sync complete/ : /File uploaded successfully/
  const notice = page
    .getByText(/Sync complete|File uploaded successfully|Upload failed for|Failed to compare files/)
    .last()
  await notice.waitFor({ timeout: 360000 })
  const message = (await notice.innerText()).trim()
  if (failure) assert.match(message, /Upload failed for/)
  else assert.match(message, success)
  console.log('Directory', message.slice(0, 120))
}

async function verify(page, rows, expected) {
  const hashes = new Set()
  for (const entry of rows) hashes.add(await fileHash(page, entry.id))
  assert.equal(hashes.size, expected.length)
  for (const file of expected)
    assert.ok(hashes.has(sha256(fs.readFileSync(file))), 'Directory byte mismatch')
}

async function createCollection(page, label) {
  const collection = await api(page, '/api/v1/knowledge/create', {
    name: label,
    description: 'Disposable local acceptance collection',
    access_grants: [],
  })
  return { id: collection.id, name: collection.name, type: 'collection' }
}

if (require.main === module)
  run(async ({ page }) => {
    assert.ok(artifacts && path.isAbsolute(artifacts))
    // Run the native file-input path. Playwright cannot drive Chrome's OS-specific
    // File System Access dialog. The real directory listing and server diff are used.
    await page.addInitScript(() => {
      delete window.showDirectoryPicker
    })
    await loginChat(page)
    const tag = Date.now().toString(36)
    const dir = create(artifacts)
    const root = path.join(dir, 'folder')
    const east = path.join(root, 'east', 'reference.txt')
    const west = path.join(root, 'west', 'reference.txt')
    const retired = path.join(root, 'west', 'old.txt')
    const added = path.join(root, 'north', 'packing.txt')
    const data = { tag }
    for (const key of ['folder', 'other', 'files', 'empty']) {
      data[key] = await createCollection(page, 'Lab ' + tag + ' ' + key)
      checkpoint('library', data)
    }
    try {
      await directory(page, data.files, path.join(dir, 'files'))
      const docs = await processed(page, data.files.id, 3)
      await verify(
        page,
        docs,
        ['sample.pdf', 'notes.txt', 'config.ts'].map(n => path.join(dir, 'files', n))
      )
      const pdf = docs.find(d => d.filename === 'sample.pdf')
      data.pdf = { file: pdf.id, sha256: await fileHash(page, pdf.id) }
      console.log('Text, PDF and TypeScript uploads verified')
      checkpoint('library', data)
      await directory(page, data.other, path.join(dir, 'other'))
      const independent = await processed(page, data.other.id, 1)
      await directory(page, data.folder, root)
      const original = await processed(page, data.folder.id, 3)
      const names = original.filter(d => d.filename === 'reference.txt')
      assert.equal(names.length, 2)
      assert.notEqual(names[0].directory_id, names[1].directory_id)
      await verify(page, original, [east, west, retired])
      console.log('Duplicate basenames retained in two subdirectories')

      const snapshot = rows => rows.map(f => [f.id, f.hash]).sort()
      fs.writeFileSync(east, 'The east depot now uses case COPPER-128.')
      fs.unlinkSync(retired)
      fs.mkdirSync(path.dirname(added))
      fs.writeFileSync(added, 'The north depot uses packing note AZURE-306.', { flag: 'wx' })
      assert.deepEqual(snapshot(await files(page, data.folder.id)), snapshot(original))
      await directory(page, data.folder, root, true)
      await verify(page, await processed(page, data.folder.id, 3), [east, west, added])
      console.log('Manual update, addition and removal verified')
      await screenshot(page, 'directory-sync')

      // Interrupt exactly one replacement upload after its diff. Retry through
      // the same menu and check the real persisted bytes of both collections.
      fs.writeFileSync(east, 'The east depot now uses case GOLD-713.')
      const fail = url => url.origin === ai && url.pathname === '/api/v1/files/'
      let interrupted = false
      await page.route(fail, async route => {
        if (!interrupted && route.request().method() === 'POST') {
          interrupted = true
          await route.abort('failed')
        } else await route.continue()
      })
      await directory(page, data.folder, root, true, true)
      await page.unroute(fail)
      assert.ok(interrupted)
      await directory(page, data.folder, root, true)
      await verify(page, await processed(page, data.folder.id, 3), [east, west, added])
      assert.deepEqual(snapshot(await files(page, data.other.id)), snapshot(independent))
      await verify(page, independent, [path.join(dir, 'other', 'reference.txt')])
      assert.equal(fs.existsSync(retired), false)
      console.log('Failed upload, retry and independent collection verified')
      checkpoint('library', { ...data, complete: true })
    } catch (error) {
      await screenshot(page, 'knowledge-failure')
      throw error
    }
  })
