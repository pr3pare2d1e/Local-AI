// Use only dedicated synthetic data from knowledge.cjs. Test source documents as
// well as assistant output so a lucky answer never overrides a scope failure.
const { ai, assert, run, screenshot } = require('./client.cjs')
const { api, loginChat, send, checkpoint, saved, fileHash } = require('./webui.cjs')

const ids = ['GOLD-713', 'SKY-382', 'AZURE-306', 'OAK-740', 'TANGERINE-814', 'OCEAN-620', 'IRIS-679']
const retired = ['COPPER-128', 'JADE-921', 'AMBER-053']
const memories = ['MINT-416', 'TEAL-457', 'SAGE-539', 'RUBY-278', 'VIOLET-876']
const codes = [...ids, ...retired, ...memories, 'LIME-431']
const folderRoute = '/api/v1/folders/'
const memoryRoute = '/api/v1/memories/'

async function makeFolder(page, name, files = [], parent_id = null) {
  const folder = await api(page, folderRoute, { name, data: { files }, parent_id })
  assert.ok(folder?.id)
  return folder.id
}

async function enter(page, id) {
  const folder = id && (await api(page, folderRoute + id))
  await page.goto(ai + (id ? '/folders/' + id : '/'), { waitUntil: 'domcontentloaded', timeout: 90000 })
  if (folder) {
    const overview = page.getByRole('tab', { name: folder.name, exact: true }).first()
    await overview.waitFor({ timeout: 90000 })
    // A project remembers its last selected tab across new browser sessions.
    await page.waitForTimeout(1200)
    await overview.click()
    await page.getByText('Edit Folder', { exact: true }).last().waitFor({ timeout: 90000 })
  }
  const input = page.locator('[contenteditable="true"][id^="chat-input"]:visible').last()
  await input.waitFor({ timeout: 120000 })
  const key = await input.getAttribute('id')
  if (id) assert.ok(page.url().includes('/folders/' + id), 'Expected the selected project')
  return key
}

function evidence(last) {
  const sources = last.sources || []
  const context = (last.output || []).filter(o => o.type === 'function_call_output')
  return { sources, data: JSON.stringify(sources), recall: JSON.stringify(context) }
}

function matchPassages(sources, collection, expected) {
  const passages = sources.flatMap(s => s.document.map((text, i) => ({ text, meta: s.metadata[i] })))
  const refs = []
  for (const [code, filename] of Object.entries(expected)) {
    const entry = passages.find(p => p.text.includes(code))
    assert.ok(entry && entry.meta, 'Missing passage metadata for ' + code)
    assert.equal(entry.meta.knowledge_id, collection.id, 'Unrelated knowledge collection')
    assert.ok([entry.meta.name, entry.meta.source].includes(filename), 'Wrong source file for ' + code)
    if (filename === 'reference.txt') refs.push(entry.meta)
  }
  assert.equal(new Set(refs.map(m => m.directory_id)).size, refs.length)
  assert.equal(new Set(refs.map(m => m.file_id)).size, refs.length)
}

async function ask(page, name, folder, question, docs = [], facts = [], answers = []) {
  const input = await enter(page, folder)
  const result = await send(page, question, input)
  const persisted = await api(page, '/api/v1/chats/' + result.path.slice(3))
  assert.equal(persisted.folder_id ?? null, folder, 'Unexpected project on saved chat')
  const { last, tools } = await saved(page, result.path)
  const turns = Object.values(persisted.chat.history.messages).filter(m => m.role === 'user')
  assert.equal(turns.length, 1, 'A prior chat was reused')
  assert.equal(turns[0].content, question)
  const { data, sources, recall } = evidence(last)
  await screenshot(page, 'project-' + name)
  checkpoint('project-' + name, { path: result.path, tools, folder })
  console.log(
    name,
    'sources',
    sources.length,
    'tools',
    tools,
    'document matches',
    ids.filter(c => data.includes(c)),
    'memory matches',
    memories.filter(c => recall.includes(c)),
    'answer matches',
    codes.filter(c => last.content.includes(c))
  )
  assert.deepEqual(
    tools.filter(n => n !== 'recall_memories'),
    [],
    'Unrequested tool call'
  )
  assert.ok(!last.error && last.content.trim(), 'No assistant answer')
  for (const code of docs) assert.ok(data.includes(code), 'Missing retrieved passage for ' + code)
  for (const code of facts) assert.ok(recall.includes(code), 'Missing recalled memory for ' + code)
  for (const code of codes.filter(c => !docs.includes(c) && !facts.includes(c))) {
    assert.ok(
      !data.includes(code) && !recall.includes(code) && !last.content.includes(code),
      'Cross-project or stale fact ' + code
    )
  }
  if (!docs.length) {
    // An explicitly attached, empty collection has a native source badge.
    // It may contain no passages or file metadata and must be the selected ID.
    if (name === 'empty' && sources.length) {
      assert.equal(sources.length, 1)
      assert.equal(sources[0].source.type, 'collection')
      assert.equal(sources[0].source.id, checkpoint('library').empty.id)
      assert.deepEqual(sources[0].document, [])
      assert.deepEqual(sources[0].metadata, [])
    } else assert.equal(sources.length, 0, 'Unexpected sources')
  }
  for (const code of answers) assert.ok(last.content.includes(code), 'Answer did not use ' + code)
  return sources
}

async function initialize(page) {
  const data = checkpoint('library')
  assert.equal(data.complete, true)
  const plan = { tag: data.tag }
  const prefix = 'Acceptance ' + Date.now().toString(36) + ' '
  for (const name of ['folder', 'other', 'files', 'empty', 'none', 'removed']) {
    const collection = name === 'removed' ? data.other : data[name]
    plan[name] = await makeFolder(page, prefix + name, collection ? [collection] : [])
    checkpoint('projects', plan)
  }
  plan.nested = await makeFolder(page, prefix + 'nested', [], plan.folder)
  const before = await api(page, folderRoute + plan.removed)
  assert.equal(before.data.files[0].id, data.other.id)
  await api(page, folderRoute + plan.removed + '/update', { data: { files: [] } })
  assert.equal((await api(page, folderRoute + plan.removed)).data.files?.length || 0, 0)
  plan.configured = true
  checkpoint('projects', plan)
  console.log('Attached collections, empty project, subfolder and removed attachment prepared')
}

async function memory(page, plan, action) {
  const add = async (content, folder_id = null) => {
    const row = await api(page, memoryRoute + 'add', { type: 'user', content, folder_id, path: '' })
    assert.equal(row.content, content)
    assert.equal(row.folder_id, folder_id)
    return row.id
  }
  const check = async (id, expected, forbidden) => {
    const rows = await api(page, memoryRoute + (id ? '?folder_id=' + id : ''))
    const text = rows.map(r => r.content).join('\n')
    for (const code of expected) assert.ok(text.includes(code), 'Missing saved memory ' + code)
    for (const code of forbidden) assert.ok(!text.includes(code), 'Unexpected saved memory ' + code)
  }
  if (action === 'setup') {
    assert.ok(!plan.preference, 'Already prepared')
    plan.preference = await add('My preferred notebook label is MINT-416.')
    plan.spare = await add('My disposable sketch label is VIOLET-876.')
    plan.east = await add('The project decision is to use label SAGE-539.', plan.folder)
    plan.west = await add('The project decision is to use label RUBY-278.', plan.other)
    checkpoint('projects', plan)
    await check(null, ['MINT-416', 'VIOLET-876'], ['SAGE-539', 'RUBY-278'])
  } else if (action === 'edit') {
    assert.ok(plan.preference && plan.spare && !plan.changed)
    await api(page, memoryRoute + plan.preference + '/update', {
      content: 'My preferred notebook label is TEAL-457.',
    })
    assert.equal(await api(page, memoryRoute + plan.spare, undefined, 'DELETE'), true)
    plan.changed = true
    checkpoint('projects', plan)
  }
  if (plan.changed) await check(null, ['TEAL-457'], ['MINT-416', 'VIOLET-876', 'SAGE-539', 'RUBY-278'])
  await check(plan.folder, ['SAGE-539'], ['RUBY-278'])
  await check(plan.other, ['RUBY-278'], ['SAGE-539'])
  console.log('Stored memory verified', action)
}

async function test(page, part) {
  if (part === 'setup') return initialize(page)
  const plan = checkpoint('projects')
  const data = checkpoint('library')
  assert.ok(plan.configured && plan.tag === data.tag)
  const personal = plan.changed ? ['TEAL-457'] : plan.preference ? ['MINT-416', 'VIOLET-876'] : []
  const question =
    'Read the attached project sources. List the text reference, syntheticFlag and PDF approval code. Use their exact values.'
  if (part === 'docs') {
    assert.equal(await fileHash(page, data.pdf.file), data.pdf.sha256)
    const required = ids.slice(4)
    const sources = await ask(page, part, plan.files, question, required, personal, required)
    matchPassages(sources, data.files, {
      'TANGERINE-814': 'notes.txt',
      'OCEAN-620': 'config.ts',
      'IRIS-679': 'sample.pdf',
    })
  } else if (['folder', 'other'].includes(part)) {
    const east = part === 'folder'
    const required = east ? ids.slice(0, 3) : ['OAK-740']
    const prompt = east
      ? 'What are the east and west depot case codes and the north packing note? List the three codes.'
      : 'What is the independent test project code in the attached reference? Give only that code.'
    const facts = plan.preference ? [...personal, east ? 'SAGE-539' : 'RUBY-278'] : []
    const sources = await ask(page, part, plan[part], prompt, required, facts, required)
    matchPassages(
      sources,
      data[part],
      east
        ? { 'GOLD-713': 'reference.txt', 'SKY-382': 'reference.txt', 'AZURE-306': 'packing.txt' }
        : { 'OAK-740': 'reference.txt' }
    )
  } else if (['none', 'empty', 'removed', 'nested'].includes(part)) {
    await ask(
      page,
      part,
      plan[part],
      'What code is in the attached reference? If there is no source, answer UNKNOWN.',
      [],
      personal
    )
  } else if (['memories', 'edit', 'verify'].includes(part)) {
    await memory(page, plan, part === 'memories' ? 'setup' : part)
  } else if (part === 'first' || part === 'second') {
    for (const key of ['folder', 'other']) {
      const east = key === 'folder'
      const required = east ? ids.slice(0, 3) : ['OAK-740']
      const decision = east ? 'SAGE-539' : 'RUBY-278'
      await ask(
        page,
        part + '-' + key,
        plan[key],
        'From saved memories, what is my preferred notebook label and what is the project decision label? Give the two exact labels.',
        required,
        [...personal, decision],
        [personal[0], decision]
      )
    }
  } else if (part === 'personal') {
    await ask(
      page,
      part,
      null,
      'What is my preferred notebook label? Give just the label.',
      [],
      personal,
      [personal[0]]
    )
  } else throw Error('Unknown project scenario')
}

if (require.main === module)
  run(async ({ page }) => {
    const parts = (
      process.env.LOCALAI_PROJECT_CASES ||
      'setup,docs,folder,other,empty,none,removed,nested,memories,first,edit,second,personal'
    ).split(',')
    await loginChat(page)
    try {
      for (const part of parts) await test(page, part)
    } catch (err) {
      await screenshot(page, 'project-failure')
      throw err
    }
  })
