import {
  ClipboardCheck,
  Clock3,
  Cpu,
  Image as ImageIcon,
  LayoutDashboard,
  LoaderCircle,
  MessageSquare,
  Network,
  RadioTower,
  RotateCw,
  Search,
} from 'lucide-react'
import { age, canRestart, names, type Audit, type Service, type ServiceId } from './health'

const icons = {
  'open-webui': MessageSquare,
  'llama-cpp': Cpu,
  comfyui: ImageIcon,
  searxng: Search,
  traefik: Network,
  backend: RadioTower,
  frontend: LayoutDashboard,
}
const roles = {
  'open-webui': 'Chat & knowledge',
  'llama-cpp': 'Text & vision',
  comfyui: 'Image workflows',
  searxng: 'Web search',
  traefik: 'Routing',
  backend: 'Service control',
  frontend: 'Monitoring',
}

function operationLabel(event: Audit) {
  if (!event.service) return 'Health check'
  if (event.op === 'select') return names[event.service] + ' → ' + event.destination?.toUpperCase()
  return 'Restart ' + names[event.service]
}

function duration(event: Audit) {
  if (!event.finished) return 'In progress'
  const elapsed = Date.parse(event.finished) - Date.parse(event.started)
  return Math.max(0, Math.round(elapsed / 1000)) + 's'
}

export function History({ events }: { events: Audit[] }) {
  if (!events.length)
    return (
      <div className="empty">
        <Clock3 />
        No operations recorded yet.
      </div>
    )
  return (
    <section className="tableWrap">
      <table>
        <thead>
          <tr>
            <th>Operation</th>
            <th>Started</th>
            <th>Duration</th>
            <th>Result</th>
          </tr>
        </thead>
        <tbody>
          {events.map((event, index) => (
            <tr key={index}>
              <td>
                <span className="service">
                  <span className="symbol">
                    {event.op === 'select' ? <Cpu /> : event.service ? <RotateCw /> : <ClipboardCheck />}
                  </span>
                  {operationLabel(event)}
                </span>
              </td>
              <td>
                {new Date(event.started).toLocaleString([], {
                  month: 'short',
                  day: 'numeric',
                  hour: '2-digit',
                  minute: '2-digit',
                })}
              </td>
              <td>{duration(event)}</td>
              <td>
                <span className={event.result === 'ok' ? 'pill ready' : 'pill degraded'}>
                  {event.result === 'ok' ? 'Passed' : event.result.replaceAll('_', ' ')}
                </span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}

function managementLabel({ compute }: Service) {
  if (compute?.location !== 'external') return 'Terminal only'
  // Legacy image workers predate the shared selector and GPU proof fields.
  return compute.selector || compute.proven !== undefined ? 'Managed remotely' : 'Managed on Windows'
}

type ServiceTableProps = {
  services: Service[]
  now: number
  stale: boolean
  paused: boolean
  restarting?: ServiceId
  onRestart: (id: ServiceId) => void
}

export function ServiceTable({
  services,
  now,
  stale,
  paused,
  restarting,
  onRestart,
}: ServiceTableProps) {
  return (
    <section className="tableWrap">
      <table className="services">
        <thead>
          <tr>
            <th>Service</th>
            <th>Role</th>
            <th>Status</th>
            <th>Uptime</th>
            <th>Recovery</th>
          </tr>
        </thead>
        <tbody>
          {services.map(service => {
            const Icon = icons[service.id]
            const inProgress = restarting === service.id
            const state = inProgress ? 'restarting' : stale ? 'stale' : service.state
            return (
              <tr key={service.id}>
                <td>
                  <span className="service">
                    <span className={'symbol ' + service.id}>
                      <Icon />
                    </span>
                    {names[service.id]}
                  </span>
                </td>
                <td>{roles[service.id]}</td>
                <td>
                  <span className={'pill ' + state}>
                    <i />
                    {state}
                  </span>
                </td>
                <td>{service.running ? age(service.since, now) : '—'}</td>
                <td>
                  {canRestart(service) ? (
                    <button
                      className="plain recover"
                      disabled={paused || service.state === 'missing'}
                      aria-label={'Restart ' + names[service.id]}
                      onClick={() => onRestart(service.id)}
                    >
                      {inProgress ? <LoaderCircle className="spin" /> : <RotateCw />}
                      <span>{inProgress ? 'Restarting' : 'Restart'}</span>
                    </button>
                  ) : (
                    <span className="terminal">{managementLabel(service)}</span>
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </section>
  )
}
