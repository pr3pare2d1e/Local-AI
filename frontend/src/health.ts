export const serviceIds = [
  'open-webui',
  'llama-cpp',
  'comfyui',
  'searxng',
  'traefik',
  'backend',
  'frontend',
] as const
export type ServiceId = (typeof serviceIds)[number]
export type Health = 'ready' | 'degraded' | 'missing' | 'stopped' | 'starting'
export type Processor = 'cpu' | 'cuda'
export type Destination = 'cpu' | 'gpu'
export type Selection = { service: 'llama-cpp' | 'comfyui'; destination: Destination; revision: string }
export type GPU = {
  name: string
  driver: string
  usedMiB: number | null
  totalMiB: number | null
  freeMiB: number | null
  utilization: number | null
  temperature: number | null
}
export const issues = {
  stale: 'Health data expired. Check both system clocks and the connection.',
  uncertain: 'A request needs reconciliation in Ubuntu. Keep the original worker running.',
  stopped: 'Worker stopped. Check its configuration before restarting.',
  device_mismatch: 'Device assignment changed. Verify the card in Ubuntu.',
  gpu_unavailable: 'GPU unavailable. Check the driver and assignment or select CPU in Ubuntu.',
  not_ready: 'Worker unavailable. Check startup and available memory.',
  unexpected_processor: 'Processor mismatch. Verify the worker build and assignment.',
  incompatible: 'Worker mismatch. Check the model, projector and installed release.',
  route_failed: 'Private connection failed. Check the worker and its certificates.',
  out_of_memory: 'Insufficient memory. Free memory or select a different processor in Ubuntu.',
  switching: 'An interrupted processor change needs recovery in Ubuntu.',
}
export type Compute = {
  processor: Processor
  effective: Processor | null
  device: string | null
  model: string
  location: 'local' | 'worker' | 'external'
  gpu: GPU | null
  issue: keyof typeof issues | null
  activity?: 'idle' | 'busy' | 'unknown'
  releasePending?: boolean
  selector?: { revision: string; destinations: Destination[] }
  standby?: 'ready' | 'busy' | 'offline' | 'incompatible'
  proven?: boolean
  pending?: boolean
  cache?: 'verified' | 'missing' | 'invalid' | 'loading' | 'unavailable'
}
export type Service = {
  id: ServiceId
  state: Health
  running: boolean
  ready: boolean
  route: boolean | null
  since: string | null
  compute?: Compute
}

export function processorName(value: Processor | null) {
  return value === 'cuda' ? 'GPU' : value === 'cpu' ? 'CPU' : 'Unconfirmed'
}

export function memoryUsage(gpu: GPU) {
  if (gpu.usedMiB === null || !gpu.totalMiB || gpu.usedMiB < 0 || gpu.usedMiB > gpu.totalMiB) return null
  return {
    used: (gpu.usedMiB / 1024).toFixed(1),
    total: (gpu.totalMiB / 1024).toFixed(1),
    percent: Math.round((100 * gpu.usedMiB) / gpu.totalMiB),
  }
}
export type Audit = {
  op: 'check' | 'restart' | 'select'
  service: ServiceId | null
  destination?: Destination
  started: string
  finished: string | null
  result: string
}
export type Snapshot = {
  mode: 'dev' | 'deploy' | 'restore'
  checkedAt: string
  services: Service[]
  healthy: boolean
  complete: boolean
  events?: Audit[]
  selecting?: boolean
}

export const names: Record<ServiceId, string> = {
  'open-webui': 'Open WebUI',
  'llama-cpp': 'llama.cpp',
  comfyui: 'ComfyUI',
  searxng: 'SearXNG',
  traefik: 'Traefik',
  backend: 'Operations API',
  frontend: 'Dashboard',
}

export function permitted(id: string) {
  return ['open-webui', 'llama-cpp', 'comfyui', 'searxng'].includes(id)
}

export function canRestart(service: Pick<Service, 'id' | 'compute'>) {
  // External workers report health here. Their host owns their lifecycle.
  return permitted(service.id) && service.compute?.location !== 'external'
}

export function selectionFor(service?: Pick<Service, 'id' | 'compute'>): Selection | undefined {
  if (!service || (service.id !== 'llama-cpp' && service.id !== 'comfyui')) return
  const compute = service.compute
  if (
    !compute?.selector ||
    compute.activity === 'busy' ||
    compute.pending ||
    compute.issue === 'uncertain' ||
    compute.issue === 'switching'
  )
    return
  const { destinations, revision } = compute.selector
  const destination = compute.processor === 'cpu' ? 'gpu' : 'cpu'
  // An unreachable GPU must never block a prepared return to local CPU.
  // Older snapshots omit standby and rely on the selector's destination list.
  if (destination === 'gpu' && compute.standby !== undefined && compute.standby !== 'ready') return
  if (!/^[0-9a-f]{64}$/.test(revision) || !destinations.includes(destination)) return
  return { service: service.id, destination, revision }
}

export function age(iso: string | null, now: number) {
  if (!iso) return '—'
  const minutes = Math.floor((now - Date.parse(iso)) / 60000)
  if (!Number.isFinite(minutes)) return '—'
  if (minutes < 1) return '< 1 min'
  if (minutes < 60) return `${minutes} min`
  if (minutes < 1440) return `${Math.floor(minutes / 60)}h ${minutes % 60}m`
  return `${Math.floor(minutes / 1440)}d ${Math.floor(minutes / 60) % 24}h`
}

export function stale(lastSuccess: number, now: number) {
  return !lastSuccess || now - lastSuccess > 60000
}

export function observedTime(value: string, now: number, locale?: string) {
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return '—'
  const today = new Date(now)
  if (date.toDateString() === today.toDateString()) {
    return date.toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit', second: '2-digit' })
  }
  return date.toLocaleString(locale, {
    day: 'numeric',
    month: 'short',
    year: date.getFullYear() === today.getFullYear() ? undefined : 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}
