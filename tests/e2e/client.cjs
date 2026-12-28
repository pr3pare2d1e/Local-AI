const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const { select, transport } = require('./target.cjs')

const test = path.basename(process.argv[1] || '', '.cjs')
const { ai, platform, digest } = select(process.env, test)
const { chromium } = require('playwright')
const port = Number(new URL(ai).port || (ai.startsWith('https:') ? 443 : 80))

function privatePath(file) {
  assert.ok(file && path.isAbsolute(file), 'Supply an absolute private path')
  const resolved = fs.realpathSync(file)
  const relative = path.relative(path.resolve(__dirname, '../..'), resolved)
  assert.ok((relative.startsWith('..' + path.sep) || path.isAbsolute(relative)) &&
    !/(^|[\\/])OneDrive[^\\/]*([\\/]|$)/i.test(resolved), 'Use private unsynced storage outside the project')
  return resolved
}

const file = process.env.LOCALAI_CREDENTIALS
const credentials = JSON.parse(fs.readFileSync(privatePath(file), 'utf8'))
const artifacts = process.env.LOCALAI_EVIDENCE && privatePath(process.env.LOCALAI_EVIDENCE)
const timings = []

function recordReply(start, { firstMs, totalMs, frames }) {
  // Initial activity can be a citation or a tool card. Do not label this
  // number as first-token latency for retrieval and tool turns.
  timings.push({ start: new Date(start).toISOString(), firstVisibleMs: firstMs, totalMs, frames })
}

// Keep HTTPS on its verified name. Bypass OS resolution only for guest loopback HTTP.
async function request(context, endpoint, options = {}) {
  const url = new URL(endpoint)
  assert.ok([platform, ai].includes(url.origin))
  const cookies = await context.cookies(url.origin)
  const headers = {
    ...options.headers, host: url.host, cookie: cookies.map(c => c.name + '=' + c.value).join('; ')
  }
  return context.request.fetch(transport(url.origin) + url.pathname + url.search, {
    ...options, headers, maxRedirects: 0, timeout: 90000
  })
}
const screenshot = async (page, name) => {
  if (artifacts) await page.screenshot({ path: path.join(artifacts, name + '.png'), fullPage: true })
}

async function loginOps(page) {
  await page.goto(platform)
  const field = page.locator('#password')
  await field.waitFor({ timeout: 45000 })
  assert.equal(new URL(page.url()).origin, platform)
  await screenshot(page, 'operations-login')
  await field.fill(credentials.operator)
  await field.press('Enter')
  await page.getByRole('heading', { name: 'Service overview' }).waitFor()
  await page.locator('table.services tbody tr').first().waitFor({ timeout: 60000 })
}

async function run(task) {
  const started = new Date().toISOString()
  let passed = false
  const browser = await chromium.launch({ headless: true,
    executablePath: process.env.LOCALAI_BROWSER || undefined, args: ['--disable-background-networking'] })
  try {
    const context = await browser.newContext({ viewport: { width: 1366, height: 940 } })
    const page = await context.newPage()
    page.setDefaultTimeout(30000)
    await task({ browser, page, context })
    passed = true
  } catch (err) {
    // Do not serialize browser state, cookies, passwords or input values on failure.
    console.error(String(err.message).split('\n')[0].slice(0, 220))
    process.exitCode = 1
  } finally {
    await browser.close()
    if (artifacts && path.isAbsolute(artifacts)) {
      const choice = process.env.LOCALAI_IMAGE || process.env.LOCALAI_WEB || process.env.LOCALAI_PROJECT_CASES ||
        process.env.LOCALAI_CASE || process.env.LOCALAI_RESTART || (process.env.LOCALAI_DIAGRAM ? 'diagram' : '') ||
        (process.env.LOCALAI_CONTEXT_COMPARE ? 'compare' : process.env.LOCALAI_MEMORY_WRITE ? 'write' : '')
      const variant = /^[a-z0-9,-]{1,140}$/.test(choice) ? choice : ''
      fs.appendFileSync(path.join(artifacts, 'runs.jsonl'), JSON.stringify({
        started, ended: new Date().toISOString(), port, test, variant, passed, timings, lab: digest
      }) + '\n', { mode: 0o600 })
    }
  }
}

module.exports = { ai, platform, credentials, screenshot, loginOps, run, assert, artifacts, request, recordReply, transport }
