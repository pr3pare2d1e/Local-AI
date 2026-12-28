// Select the browser target before reading credentials or launching Playwright.
const assert = require('node:assert/strict')
const path = require('node:path')
const { execFileSync } = require('node:child_process')

function execute(program, args) {
  return execFileSync(program, args, { encoding: 'utf8', windowsHide: true, timeout: 45000,
    shell: false, stdio: ['ignore', 'pipe', 'pipe'], maxBuffer: 16384 }).trim()
}

function select(env, test, os = process.platform, invoke = execute) {
  const directory = env.LOCALAI_LAB
  const mode = env.LOCALAI_MODE
  if (env.LOCALAI_HANDOVER !== undefined) {
    assert.ok(env.LOCALAI_HANDOVER === 'legacy-owner' && env.LOCALAI_TEST_PORT === '80' &&
      directory === undefined && mode === undefined && (test === 'access' || test === 'operations' ||
      (test === 'chat' && env.LOCALAI_CASE === 'temporary')), 'Invalid owner handover scenario')
    return { ai: 'http://ai.localhost', platform: 'http://platform.localhost', digest: null }
  }
  assert.equal(env.LOCALAI_TEST_PORT, undefined, 'Remove the obsolete loopback port setting')
  assert.ok(directory && path.isAbsolute(directory) && !/(^|[\\/])OneDrive[^\\/]*([\\/]|$)/i.test(directory))
  assert.ok(['deploy', 'dev', 'restore'].includes(mode), 'Set LOCALAI_MODE explicitly')
  if (test === 'windows' || test === 'image-receipt') assert.equal(mode, 'deploy')
  const scripts = path.resolve(__dirname, '../integration')
  let target
  if (os === 'win32') {
    target = JSON.parse(invoke('pwsh.exe', ['-NoProfile', '-NonInteractive', '-File',
      path.join(scripts, 'lab-readiness.ps1'), '-Lab', directory, '-Mode', mode, '-Phase', 'browser']))
  } else {
    assert.equal(os, 'linux')
    target = JSON.parse(invoke('python3', ['-IB', path.join(scripts, 'lab.py'), 'host', directory, mode]))
    const verified = invoke('sudo', ['-n', '/usr/bin/python3', '-IB',
      '/var/lib/localai/' + mode + '/release/tests/integration/lab.py', 'check', mode])
    assert.equal(target.digest, verified, 'Guest identity changed')
  }
  assert.equal(target.mode, mode)
  assert.match(target.digest, /^[0-9a-f]{64}$/)
  assert.equal(target.machine.purpose, 'localai-disposable-lab-v1')
  assert.match(target.machine.lab_id, /^[a-f0-9]{32}$/)
  const { ai, platform, digest } = target
  const chat = new URL(ai)
  if (chat.protocol === 'https:') {
    const prefix = 'https://la-' + target.machine.lab_id.slice(0, 12) + '-' + mode + '-'
    const tail = ai.slice((prefix + 'chat.').length)
    assert.match(tail, /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.ts\.net$/)
    assert.equal(ai, prefix + 'chat.' + tail)
    assert.equal(platform, prefix + 'ops.' + tail)
  } else {
    assert.equal(os, 'linux', 'Use the approved private HTTPS pair on Windows')
    assert.ok(Number(chat.port) >= 1024)
    assert.equal(ai, 'http://ai.localhost:' + chat.port)
    assert.equal(platform, 'http://platform.localhost:' + chat.port)
  }
  assert.equal(new URL(ai).origin, ai)
  assert.equal(new URL(platform).origin, platform)
  return { ai, platform, digest }
}

function transport(origin) {
  const url = new URL(origin)
  return url.protocol === 'https:' ? url.origin : 'http://127.0.0.1:' + (url.port || '80')
}

module.exports = { select, transport }
