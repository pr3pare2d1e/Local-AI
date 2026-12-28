import { ArrowRightLeft, Cpu, FileText, Image, MessageSquare } from 'lucide-react'
import {
  issues,
  memoryUsage,
  processorName,
  selectionFor,
  type Compute,
  type GPU,
  type Selection,
  type Service,
} from './health'

function Metrics({ gpu }: { gpu: GPU }) {
  const usage = memoryUsage(gpu)
  return (
    <div className="gpuMetrics">
      <div>
        <span>
          VRAM <b>{usage ? `${usage.used} / ${usage.total} GiB` : '—'}</b>
        </span>
        <span>
          Load <b>{gpu.utilization === null ? '—' : gpu.utilization + '%'}</b>
        </span>
        <span>
          Temp <b>{gpu.temperature === null ? '—' : gpu.temperature + ' °C'}</b>
        </span>
      </div>
      {usage && <progress max="100" value={usage.percent} aria-label="GPU memory used" />}
    </div>
  )
}

function issueMessage(issue: keyof typeof issues, legacy: boolean) {
  if (!legacy) return issues[issue] || 'Check this service in Ubuntu.'
  // Older Windows gateways have a different pairing and recovery procedure.
  switch (issue) {
    case 'route_failed':
      return 'Windows worker unreachable. Check the private connection.'
    case 'incompatible':
      return 'Verify the paired Windows worker, run and model.'
    case 'out_of_memory':
    case 'stale':
    case 'uncertain':
      return issues[issue]
    default:
      return 'Check the Windows worker and its GPU. Select CPU in Ubuntu if needed.'
  }
}

function actionHint(compute: Compute, stale: boolean, next?: Selection) {
  if (stale) return 'Refresh to change'
  if (compute.processor === 'cpu' && compute.standby) return 'GPU worker ' + compute.standby
  if (compute.pending || compute.activity === 'busy') return 'In use'
  if (!next) return 'No alternative ready'
  return next.destination === 'cpu' ? 'Local processing' : 'Private worker'
}

export function Processing({
  services,
  stale,
  paused,
  select,
}: {
  services: Service[]
  stale: boolean
  paused: boolean
  select: (next: Selection) => void
}) {
  const textDevice = services.find(s => s.id === 'llama-cpp')?.compute
  const imageDevice = services.find(s => s.id === 'comfyui')?.compute
  // Two workers can report the same physical card. Show its memory and load once.
  const shared =
    textDevice?.device &&
    textDevice.device === imageDevice?.device &&
    textDevice.location === 'external' &&
    imageDevice.location === 'external'
  const sharedMetrics = shared ? (textDevice.gpu ?? imageDevice.gpu) : null
  const cards = services.flatMap(({ id, compute }) => {
    if (!compute || (id !== 'llama-cpp' && id !== 'comfyui')) return []
    const { device, model, issue, location, processor, effective, gpu, activity, releasePending } =
      compute
    const remote = location === 'external'
    const legacy = remote && !compute.selector && compute.proven === undefined
    const text = id === 'llama-cpp'
    const Icon = text ? MessageSquare : Image
    const assigned = processorName(processor)
    const active = stale ? 'Stale' : processorName(effective)
    const next = selectionFor({ id, compute })
    return [
      <article key={id} className="processor" data-role={id}>
        <div className="computeTitle">
          <span className={'symbol ' + id}>
            <Icon />
          </span>
          <div>
            <h2>{text ? 'Chat & vision' : 'Image generation & editing'}</h2>
            <p>
              {model} · {legacy ? 'Windows' : location === 'local' ? 'Ubuntu' : 'Private worker'}
              {!stale && (activity === 'busy' ? ' · Busy' : activity === 'idle' ? ' · Idle' : '')}
            </p>
          </div>
          <span
            className={'device ' + (stale || !effective ? 'unknown' : effective)}
            aria-label={`Configured ${assigned}. Active ${active}.`}
          >
            <Cpu size={15} />
            {active}
          </span>
        </div>
        {(device || stale || issue || processor !== effective || compute.selector) && (
          <p className="assignment">
            Configured {assigned}
            {shared
              ? ' · Shared GPU'
              : device && (
                  <>
                    {' '}
                    · {gpu?.name || 'NVIDIA'} · <span title={device}>{device.slice(0, 12)}</span>
                  </>
                )}
            {!stale && compute.cache && <> · Model cache {compute.cache}</>}
          </p>
        )}
        {!stale && !shared && gpu && <Metrics gpu={gpu} />}
        {!stale && remote && compute.proven === false && !issue && (
          <p className="assignment">Waiting for GPU evidence from this run’s first request.</p>
        )}
        {!stale && compute.pending && <p className="assignment">Waiting for an unfinished request.</p>}
        {!stale && releasePending && <p className="assignment">Windows GPU release pending</p>}
        {!stale && issue && <p className="computeIssue">{issueMessage(issue, legacy)}</p>}
        {compute.selector && (
          <div className="processorAction">
            <span>{actionHint(compute, stale, next)}</span>
            <button
              className="plain"
              disabled={paused || !next}
              onClick={() => next && select(next)}
              aria-label={`Switch ${text ? 'chat and vision' : 'images and edits'} to ${processor === 'cpu' ? 'GPU' : 'CPU'}`}
            >
              <ArrowRightLeft size={14} /> Switch to {processor === 'cpu' ? 'GPU' : 'CPU'}
            </button>
          </div>
        )}
      </article>,
    ]
  })
  const webui = services.find(s => s.id === 'open-webui')
  return cards.length ? (
    <section aria-label="Inference processors" className="processing">
      {cards}
      {shared && !stale && (
        <div className="processor sharedGPU">
          <h2>Shared GPU · {sharedMetrics?.name ?? 'NVIDIA'}</h2>
          {sharedMetrics ? (
            <Metrics gpu={sharedMetrics} />
          ) : (
            <p className="assignment">Telemetry unavailable</p>
          )}
        </div>
      )}
      {webui && (
        <div className="embeddings">
          <FileText size={15} aria-hidden />
          <span>Document embeddings · MiniLM · CPU</span>
          <span>
            {stale ? 'Stale' : webui.state === 'ready' ? 'Open WebUI ready' : 'Open WebUI unavailable'}
          </span>
        </div>
      )}
    </section>
  ) : null
}
