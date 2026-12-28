// Drive the actual chat toggle. There is no direct generation endpoint in this test.
const { ai, assert, request, run, screenshot } = require('./client.cjs')
const { loginChat, send, saved, attach, checkpoint, reopen, fileHash, sha256 } = require('./webui.cjs')
const { sample } = require('./vision.cjs')

async function enable(page) {
  const active = page.locator('button[aria-label="Image"][aria-pressed="true"]')
  if (await active.isVisible()) return
  await page.locator('#input-menu-button').click()
  const item = page.getByRole('menuitemcheckbox', { name: /^Image\b/ }).first()
  if ((await item.getAttribute('aria-checked')) !== 'true') await item.click()
  await page
    .getByRole('menuitemcheckbox', { name: /^Image\b/, checked: true })
    .first()
    .waitFor()
  await page.locator('#chat-input').click()
  console.log('Image generation enabled')
}

async function inspect(page, record, original, flat = true) {
  const { last, tools } = record
  assert.equal(last.role, 'assistant')
  assert.equal(tools.filter(n => n === 'generate_image').length, 1, 'Expected one native image job')
  assert.ok(tools.every(n => ['recall_memories', 'generate_image'].includes(n)))
  const images = (last.files || []).filter(f => f.type === 'image')
  assert.equal(images.length, 1, 'Image missing on saved assistant message')
  const url = new URL(images[0].url, ai)
  assert.equal(url.origin, ai)
  const id = url.pathname.match(/^\/api\/v1\/files\/([a-f0-9-]+)\/content(?:\/|$)/i)?.[1]
  assert.ok(id, 'Returned image was not stored in Open WebUI')
  const hash = await fileHash(page, id)
  if (original) {
    assert.equal(await fileHash(page, original.file), original.sha256)
    assert.notEqual(hash, original.sha256)
    assert.notEqual(id, original.file)
  }
  const caption = last.content
    .replace(/<details[\s\S]*?<\/details>/g, '')
    .replace(/!\[.*?\]\(.*?\)/g, '')
    .trim()
  assert.ok(caption.length > 4 && /[a-z]{3}/i.test(caption), 'No text caption in the same message')
  assert.doesNotMatch(caption, /requested text is unavailable|couldn't (?:edit|confirm)|\*\*Draft\*\*/i)
  if (flat && original) {
    assert.match(caption, /\b(?:blue|circle|round)\b/i, 'Missing the requested circle caption')
    assert.doesNotMatch(
      caption,
      /\bI(?:['’]d| would) like to|\b(?:edit|update) (?:my|the) (?:picture|image)/i
    )
  }
  const message = page
    .locator('[id^=message-]')
    .filter({ has: page.locator('#response-content-container') })
    .last()
  const picture = message.locator('img[src*="' + id + '"]').first()
  await picture.scrollIntoViewIfNeeded({ timeout: 60000 })
  await picture.evaluate(async img => img.decode())
  const dimensions = await picture.evaluate(img => [img.naturalWidth, img.naturalHeight])
  assert.deepEqual(dimensions, [512, 512])
  if (original && flat) {
    // A new file or caption is insufficient. Check the requested visible
    // change in the decoded output. Keep the detailed visual review separate.
    const pixels = await picture.evaluate(img => {
      const canvas = document.createElement('canvas')
      canvas.width = canvas.height = 128
      const g = canvas.getContext('2d')
      g.drawImage(img, 0, 0, 128, 128)
      const bytes = g.getImageData(0, 0, 128, 128).data
      const result = { blue: 0, red: 0, light: 0, center: 0 }
      for (let i = 0; i < bytes.length; i += 4) {
        const r = bytes[i],
          green = bytes[i + 1],
          b = bytes[i + 2]
        const x = (i >> 2) % 128,
          y = i >> 9
        if (b > 75 && b - r > 38 && b - green > 15) {
          result.blue++
          if (Math.hypot(x - 64, y - 64) < 30) result.center++
        }
        if (r - b > 38 && r - green > 15) result.red++
        if (Math.min(r, green, b) > 210) result.light++
      }
      return result
    })
    console.log('Edited fixture color coverage at 128px', pixels)
    assert.ok(
      pixels.blue > 2400 && pixels.blue > 2 * pixels.red && pixels.light > 3200 && pixels.center > 1000,
      'Requested blue object on a light background was not visible'
    )
  }
  console.log(
    'Chat contains one saved image and caption',
    dimensions,
    'text length',
    caption.length,
    'SHA256',
    hash.slice(0, 12)
  )
  return { file: id, sha256: hash, caption: sha256(caption) }
}

async function verify(page) {
  for (const name of ['generate', 'edit']) {
    const expected = checkpoint('image-' + name)
    const record = await reopen(page, expected.path)
    const result = await inspect(page, record, expected.original)
    for (const key of ['file', 'sha256', 'caption']) assert.equal(result[key], expected[key])
    await screenshot(page, 'reopened-' + name)
  }
}

async function versions(page) {
  // Run again with the worker unavailable. Use the saved WebUI attachments.
  const original = checkpoint('image-barnaby')
  const edited = checkpoint('image-darken')
  assert.equal(edited.path, original.path)
  assert.equal(edited.original.sha256, original.sha256)
  assert.notEqual(edited.file, original.file)
  const { messages } = await reopen(page, original.path)
  async function darkFraction(data) {
    assert.ok(
      Object.values(messages).some(
        m =>
          m.role === 'assistant' && (m.files || []).some(f => f.type === 'image' && f.id === data.file)
      )
    )
    // Older turns may be outside WebUI's rendered message window.
    // Decode the exact saved bytes via the logged-in browser session.
    assert.match(data.file, /^[a-f0-9-]+$/i)
    const response = await request(page.context(), ai + '/api/v1/files/' + data.file + '/content')
    assert.ok(response.ok())
    const bytes = await response.body()
    assert.equal(sha256(bytes), data.sha256)
    return page.evaluate(async encoded => {
      const bytes = Uint8Array.from(atob(encoded), c => c.charCodeAt(0))
      const img = await createImageBitmap(new Blob([bytes], { type: 'image/png' }))
      const canvas = document.createElement('canvas')
      canvas.width = canvas.height = 128
      const ctx = canvas.getContext('2d')
      ctx.drawImage(img, 0, 0, 128, 128)
      img.close()
      const pixels = ctx.getImageData(0, 0, 128, 128).data
      let dark = 0
      for (let i = 0; i < pixels.length; i += 4) {
        if (Math.max(pixels[i], pixels[i + 1], pixels[i + 2]) < 85) dark++
      }
      return dark / (128 * 128)
    }, bytes.toString('base64'))
  }
  const before = await darkFraction(original)
  const after = await darkFraction(edited)
  console.log('Reopened both versions. Dark pixel fraction', { before, after })
  // A coarse regression signal for this specific fixture. Review the subject
  // and background in the two screenshots as well.
  assert.ok(after > before + 0.1, 'Expected a visible change from golden to black')
}

async function followup(page, mode) {
  const original = checkpoint('image-barnaby')
  const last = await reopen(page, original.path)
  const source =
    mode === 'collar'
      ? checkpoint(process.env.LOCALAI_SOURCE === 'recoat' ? 'image-recoat' : 'image-coat')
      : original
  const prompts = {
    coat: 'Can you make the dog black in the image and below give him a killer description, short and sweet like you are advertising him at an adoption day?',
    recoat:
      'Edit the original image and make the dog black. Then write a short and sweet adoption pitch.',
    darken: 'Make the dog black in the original image and give him a short, sweet adoption pitch.',
    collar: 'Give him a blue collar.',
    original: 'Give the original a green collar.',
    outage: 'Edit the original image and make the dog black. Then write a short adoption pitch.',
    question: 'What colour was the original dog? Reply in a few words.',
    ambiguous: 'Edit the first image and the second image to make the sky purple.',
  }
  const before = Object.values(last.messages).flatMap(m =>
    (m.files || []).filter(f => f.type === 'image')
  )
  assert.ok(before.some(f => f.id === source.file))
  assert.equal(await fileHash(page, source.file), source.sha256)
  const active = page.locator('button[aria-label="Image"][aria-pressed="true"]')
  if (await active.isVisible()) await active.click()
  assert.equal(await active.count(), 0, 'Image must be off before a follow-up')
  const uploads = []
  const switches = []
  page.on('request', req => {
    if (req.method() === 'POST' && new URL(req.url()).pathname.startsWith('/api/v1/files/'))
      uploads.push(1)
    if (req.method() === 'POST' && new URL(req.url()).pathname === '/api/chat/completions') {
      switches.push(!!req.postDataJSON().features?.image_generation)
    }
  })
  const reply = await send(page, prompts[mode])
  assert.equal(reply.path, original.path)
  assert.deepEqual(switches, [false], 'The browser requested image generation')
  assert.equal(uploads.length, 0, 'Follow-up uploaded a file')
  const record = await saved(page, reply.path)
  const calls = record.tools.filter(name => name === 'generate_image')
  const text = record.last.content.replace(/<details[\s\S]*?<\/details>/g, '').trim()
  console.log('Follow-up', mode, 'image calls', calls.length, 'reply characters', text.length)
  await screenshot(page, 'image-' + mode)
  if (['question', 'ambiguous', 'outage'].includes(mode)) {
    assert.equal(calls.length, mode === 'outage' ? 1 : 0)
    assert.equal((record.last.files || []).filter(f => f.type === 'image').length, 0)
    if (mode === 'outage') {
      assert.equal(
        record.last.output.filter(o => o.name === 'generate_image' && o.status === 'failed').length,
        1
      )
      assert.match(text, /couldn't.*(?:edit|confirm)/i)
      assert.match(text, /Draft[\s\S]{24,}/)
      assert.match(reply.text, /Draft/i)
    } else if (mode === 'ambiguous') {
      assert.match(text, /which picture/i)
    } else assert.ok(text.length > 1)
    assert.equal((await reopen(page, reply.path)).last.content, record.last.content)
  } else {
    const data = await inspect(page, record, source, false)
    if (['coat', 'recoat', 'darken'].includes(mode)) {
      assert.match(text, /Barnaby|adopt|home|meet|family|love/i)
      assert.doesNotMatch(text, /couldn't|unavailable|Draft|!\[/i)
    }
    checkpoint('image-' + mode, { ...data, path: reply.path, original: source })
    const again = await reopen(page, reply.path)
    assert.equal(again.last.id, record.last.id)
    assert.equal(await fileHash(page, data.file), data.sha256)
    assert.equal(again.last.content, record.last.content)
  }
  assert.equal(await fileHash(page, original.file), original.sha256)
}

async function missing(page) {
  const answer = await send(page, 'Edit the original image and make the dog black.')
  const record = await reopen(page, answer.path)
  assert.ok(!record.tools.includes('generate_image'), 'Borrowed a source from another chat')
  assert.equal((record.last.files || []).length, 0)
  assert.match(record.last.content, /couldn't load that saved image/i)
  assert.doesNotMatch(record.last.content, /Draft/)
  await screenshot(page, 'image-missing')
}

async function job(page, mode) {
  assert.ok(['generate', 'edit', 'recovery', 'barnaby'].includes(mode))
  const edit = mode === 'edit'
  await enable(page)
  let original
  if (edit) {
    const buffer = await sample(page)
    const upload = await attach(page, { name: 'graphic.png', mimeType: 'image/png', buffer })
    original = { file: upload.id, sha256: sha256(buffer) }
    assert.equal(await fileHash(page, original.file), original.sha256)
  }
  const prompt =
    mode === 'barnaby'
      ? 'Draw a cartoon golden retriever named Barnaby. Golden fur, red bow tie, sitting on green grass under a blue sky. Give him a one sentence caption.'
      : edit
        ? 'Use generate_image once to edit my attached picture. Make the circle bright blue. Keep a white background and the same shape. Then write a one sentence caption.'
        : 'Use generate_image once. Draw a small yellow sailboat on a blue lake in flat illustration style. Then give the illustration a one sentence caption.'
  const response = await send(page, prompt)
  const record = await saved(page, response.path)
  const name = 'image-' + mode
  checkpoint(name, { path: response.path, original })
  console.log('Image tools', record.tools, 'image count', (record.last.files || []).length)
  const data = await inspect(page, record, original)
  await screenshot(page, name)
  checkpoint(name, {
    ...data,
    path: response.path,
    original,
    firstMs: response.firstMs,
    totalMs: response.totalMs,
  })
}

if (require.main === module)
  run(async ({ page }) => {
    const mode = process.env.LOCALAI_IMAGE || 'generate'
    await loginChat(page)
    try {
      if (mode === 'versions') await versions(page)
      else if (mode === 'missing') await missing(page)
      else if (
        ['coat', 'recoat', 'darken', 'collar', 'original', 'question', 'outage', 'ambiguous'].includes(
          mode
        )
      )
        await followup(page, mode)
      else if (mode === 'verify') await verify(page)
      else await job(page, mode)
    } catch (err) {
      await screenshot(page, 'images-failure')
      throw err
    }
  })

// image-receipt.cjs reuses the saved output checks without submitting another job.
module.exports = { inspect }
