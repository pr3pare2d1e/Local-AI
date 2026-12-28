// Synthetic attestation only. No browser, application credentials or network.
const { select, transport } = require('../../tests/e2e/target.cjs')
const assert = require('node:assert/strict')
const env = { LOCALAI_LAB: require('node:os').tmpdir(), LOCALAI_MODE: 'deploy' }
const good = {
  mode: 'deploy', machine: { purpose: 'localai-disposable-lab-v1', lab_id: 'a'.repeat(32) },
  digest: 'b'.repeat(64), ai: 'https://la-aaaaaaaaaaaa-deploy-chat.demo.ts.net',
  platform: 'https://la-aaaaaaaaaaaa-deploy-ops.demo.ts.net'
}
const denied = (row, scenario = 'windows', settings = env) => assert.throws(
  () => select(settings, scenario, 'win32', () => JSON.stringify(row)))
const win = select(env, 'windows', 'win32', (program, args) => {
  assert.equal(program, 'pwsh.exe')
  assert.equal(args.at(-1), 'browser')
  return JSON.stringify(good)
})
assert.equal(win.platform, good.platform)
assert.equal(transport(win.platform), good.platform)
for (const bad of [{ digest: '' }, { mode: 'restore' }, { ai: good.platform }, { platform: good.ai },
  { platform: good.platform.replace('demo', 'other') }, { ai: good.ai + '@outside.test' },
  { ai: 'https://owner.demo.ts.net' }, { ai: 'http://ai.localhost' }, { ai: good.ai + '/other' },
  { machine: { ...good.machine, purpose: 'owner' } }, { machine: { ...good.machine, lab_id: 'c'.repeat(32) } }]) {
  denied({ ...good, ...bad })
}
const local = { ...good, ai: 'http://ai.localhost:18080', platform: 'http://platform.localhost:18080' }
denied(local)
const linux = (row, proof = good.digest) => select(env, 'access', 'linux', program =>
  program === 'sudo' ? proof : JSON.stringify(row))
assert.equal(transport(linux(local).ai), 'http://127.0.0.1:18080')
assert.throws(() => linux(local, 'e'.repeat(64)))
assert.throws(() => linux({ ...local, platform: 'http://platform.localhost:18081' }))
assert.throws(() => linux({ ...local, ai: 'http://ai.localhost' }))
for (const settings of [{}, { LOCALAI_TEST_PORT: '17480' }, { ...env, LOCALAI_TEST_PORT: '80' },
  { ...env, LOCALAI_MODE: 'dev' }]) denied(good, 'windows', settings)
const handover = { LOCALAI_HANDOVER: 'legacy-owner', LOCALAI_TEST_PORT: '80' }
for (const scenario of ['restart', 'images', 'chat', 'windows', 'image-receipt', 'expiry']) {
  denied(good, scenario, handover)
}
denied(good, 'access', { ...handover, ...env })
assert.equal(select(handover, 'access').digest, null)
assert.equal(select({ ...handover, LOCALAI_CASE: 'temporary' }, 'chat').digest, null)
console.log('Browser target checks passed for lab HTTPS, guest loopback, owner refusal and stale results.')
