import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  age,
  canRestart,
  memoryUsage,
  observedTime,
  permitted,
  processorName,
  selectionFor,
  serviceIds,
  stale,
  type Compute,
} from '../src/health.js'

test('each worker supports manual CPU recovery without enabling a remote restart or an unprepared GPU', () => {
  const revision = 'a'.repeat(64)
  const compute: Compute = {
    processor: 'cuda',
    effective: null,
    model: 'Test',
    device: null,
    gpu: null,
    location: 'external',
    issue: 'route_failed',
    selector: { revision, destinations: ['cpu'] },
  }
  for (const id of ['llama-cpp', 'comfyui'] as const) {
    assert.equal(canRestart({ id, compute }), false)
    assert.deepEqual(selectionFor({ id, compute }), { service: id, destination: 'cpu', revision })
    for (const change of [
      { pending: true },
      { activity: 'busy' },
      { issue: 'uncertain' },
      { processor: 'cpu' },
      { selector: undefined },
      { selector: { revision: 'bad', destinations: ['cpu'] } },
    ] as Partial<Compute>[]) {
      assert.equal(selectionFor({ id, compute: { ...compute, ...change } }), undefined)
    }
    assert.deepEqual(
      selectionFor({
        id,
        compute: {
          ...compute,
          processor: 'cpu',
          location: 'local',
          selector: { revision, destinations: ['gpu'] },
        },
      }),
      { service: id, destination: 'gpu', revision }
    )
  }
  assert.equal(selectionFor({ id: 'traefik', compute }), undefined)
})

test('external images are monitored only, including during outages', () => {
  const compute = {
    processor: 'cuda',
    effective: null,
    model: 'SD-Turbo',
    device: null,
    gpu: null,
    issue: 'route_failed',
    location: 'external',
  } as const
  assert.equal(canRestart({ id: 'comfyui', compute }), false)
  assert.equal(canRestart({ id: 'comfyui', compute: { ...compute, location: 'local' } }), true)
  assert.equal(canRestart({ id: 'open-webui' }), true)
  assert.equal(canRestart({ id: 'traefik' }), false)
})

test('a standby GPU must be ready to leave CPU, but an offline GPU never blocks manual CPU recovery', () => {
  const revision = 'c'.repeat(64)
  const compute: Compute = {
    processor: 'cpu',
    effective: 'cpu',
    location: 'local',
    model: 'Synthetic',
    device: null,
    gpu: null,
    issue: null,
    selector: { revision, destinations: ['cpu', 'gpu'] },
  }
  for (const id of ['llama-cpp', 'comfyui'] as const) {
    for (const standby of ['ready', 'busy', 'offline', 'incompatible'] as const) {
      const status = { id, compute: { ...compute, standby } }
      assert.equal(selectionFor(status)?.destination, standby === 'ready' ? 'gpu' : undefined)
      assert.equal(canRestart(status), true)
      assert.equal(
        selectionFor({
          id,
          compute: {
            ...status.compute,
            processor: 'cuda',
            effective: null,
            location: 'external',
            issue: 'route_failed',
          },
        })?.destination,
        'cpu'
      )
    }
  }
})

test('configured processors cannot turn absent telemetry into a CPU fallback', () => {
  assert.equal(processorName(null), 'Unconfirmed')
  assert.equal(processorName('cpu'), 'CPU')
  assert.equal(processorName('cuda'), 'GPU')
  const gpu = {
    name: 'Synthetic',
    driver: '1',
    totalMiB: 8192,
    usedMiB: 2048,
    freeMiB: 6144,
    temperature: null,
    utilization: null,
  }
  assert.deepEqual(memoryUsage(gpu), { used: '2.0', total: '8.0', percent: 25 })
  assert.equal(memoryUsage({ ...gpu, usedMiB: null }), null)
  assert.equal(memoryUsage({ ...gpu, totalMiB: 0 }), null)
})

test('a prior day cannot look like a later time today', () => {
  const now = new Date(2026, 0, 2, 0, 5).getTime()
  const display = (date: Date) => observedTime(date.toISOString(), now, 'en-GB')
  assert.equal(display(new Date(2026, 0, 2, 0, 1, 9)), '00:01:09')
  assert.match(display(new Date(2026, 0, 1, 23, 55)), /1 Jan.*23:55/)
  assert.match(display(new Date(2025, 11, 31, 15, 42)), /31 Dec 2025.*15:42/)
  assert.equal(observedTime('broken', now), '—')
})

test('recovery actions only appear on approved services', () => {
  assert.deepEqual(serviceIds.filter(permitted), ['open-webui', 'llama-cpp', 'comfyui', 'searxng'])
  assert.equal(permitted('all'), false)
})

test('uptime and freshness remain explicit at boundaries', () => {
  const time = Date.parse('2026-01-02T00:00:00Z')
  assert.equal(age(null, time), '—')
  assert.equal(age('2026-01-01T22:50:10Z', time), '1h 9m')
  assert.equal(age('2026-01-01T23:59:58Z', time), '< 1 min')
  assert.ok(stale(0, time))
  assert.ok(stale(time - 61000, time))
  assert.equal(stale(time, time), false)
})
