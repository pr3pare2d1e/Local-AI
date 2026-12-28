const fs = require('node:fs')
const { assert, run, screenshot } = require('./client.cjs')
const { loginChat, send, attach, saved, fileHash, checkpoint, sha256 } = require('./webui.cjs')

// A synthetic, unlabelled visual control. The filename does not disclose the answer.
async function sample(page) {
  const data = await page.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 256
    const g = canvas.getContext('2d')
    g.fillStyle = '#fff'
    g.fillRect(0, 0, 256, 256)
    g.fillStyle = '#ff0000'
    g.beginPath()
    g.arc(128, 128, 94, 0, Math.PI * 2)
    g.fill()
    return canvas.toDataURL('image/png').split(',')[1]
  })
  return Buffer.from(data, 'base64')
}

async function syntheticDiagram(page) {
  const data = await page.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = 620
    canvas.height = 220
    const g = canvas.getContext('2d')
    g.fillStyle = 'white'
    g.fillRect(0, 0, 620, 220)
    g.textAlign = 'center'
    for (const [x, label, value] of [[20, 'Request router', 'Traefik'], [340, 'Search', 'SearXNG']]) {
      g.fillStyle = '#e3f1f0'
      g.fillRect(x, 35, 260, 150)
      g.fillStyle = '#243634'
      g.font = '26px Arial'
      g.fillText(label, x + 130, 87)
      g.font = 'bold 38px Arial'
      g.fillText(value, x + 130, 144)
    }
    g.font = '42px Arial'
    g.fillText('→', 310, 121)
    return canvas.toDataURL('image/png').split(',')[1]
  })
  return Buffer.from(data, 'base64')
}

if (require.main === module) run(async ({ page }) => {
  await loginChat(page)
  const diagram = process.env.LOCALAI_DIAGRAM
  const buffer = diagram === 'synthetic' ? await syntheticDiagram(page) : diagram ? fs.readFileSync(diagram) : await sample(page)
  const uploaded = await attach(page, { name: 'graphic.png', mimeType: 'image/png', buffer })
  assert.equal(await fileHash(page, uploaded.id), sha256(buffer), 'Upload bytes changed')
  const tag = diagram ? 'diagram' : 'control'
  const result = await send(page, diagram ?
    'Read this architecture diagram. What is the name of the component that routes requests and what is the name of the software under Search? Give just these two exact names.' :
    'What color and shape do you see? Two words only.')
  const { last, tools } = await saved(page)
  checkpoint('vision-' + tag, { path: result.path, file: uploaded.id, sha256: sha256(buffer) })
  await screenshot(page, 'vision-' + tag)
  assert.deepEqual(tools.filter(name => name !== 'recall_memories'), [], 'Unexpected tool during image description')
  const text = last.content.toLowerCase()
  const targets = diagram ? ['traefik', 'searxng'] : ['red', 'circle']
  for (const target of targets) assert.ok(text.includes(target), 'Visual answer missed ' + target)
  console.log('Saved and verified visual input', tag)
})

module.exports = { sample }
