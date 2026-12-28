import { createRoot } from 'react-dom/client'
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import {
  Activity,
  ArrowRight,
  ArrowUpRight,
  Check,
  CheckCircle2,
  CircleAlert,
  Clock3,
  Cpu,
  Eye,
  EyeOff,
  KeyRound,
  LoaderCircle,
  LogOut,
  RotateCw,
  X,
} from 'lucide-react'
import { Brand, Illustration } from './Brand'
import { Processing } from './Processing'
import { ApiError, reason, request } from './api'
import { History, ServiceTable } from './StatusTables'
import {
  names,
  observedTime,
  selectionFor,
  serviceIds,
  stale,
  type Audit,
  type ServiceId,
  type Selection,
  type Snapshot,
} from './health'
import './style.css'

type Session = { csrf: string; expires: number }
const chat = location.origin.replace('platform.localhost', 'ai.localhost')

function ChatLink() {
  return (
    <a className="chatLink" href={chat} target="_blank" rel="noreferrer">
      Open chat <ArrowUpRight size={16} />
    </a>
  )
}

function SignIn({ enter, note }: { enter: (s: Session) => void; note: string }) {
  const [visible, setVisible] = useState(false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState(note)
  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const password = new FormData(event.currentTarget).get('password')
    setBusy(true)
    setMessage('')
    try {
      enter(await request<Session>('session', 'POST', '', { password }))
    } catch (err) {
      setMessage(
        err instanceof ApiError && err.status === 401
          ? 'Incorrect operations password. Try again.'
          : err instanceof ApiError && err.status === 429
            ? reason(err)
            : 'The operations API could not be reached. Try again.'
      )
    } finally {
      setBusy(false)
    }
  }
  return (
    <main className="login">
      <section className="loginPanel">
        <Brand />
        <form onSubmit={signIn}>
          <div className="loginBadge">
            <KeyRound size={23} />
          </div>
          <h1>Sign in to operations</h1>
          <p>Monitor your local services and recover them when something goes wrong.</p>
          <label htmlFor="password">Operations password</label>
          <div className="password">
            <input type="hidden" name="username" autoComplete="username" value="operator" />
            <input
              autoComplete="current-password"
              type={visible ? 'text' : 'password'}
              name="password"
              required
              maxLength={64}
              id="password"
              placeholder="Enter your password"
            />
            <button
              type="button"
              aria-label={visible ? 'Hide password' : 'Show password'}
              onClick={() => setVisible(!visible)}
            >
              {visible ? <EyeOff size={18} /> : <Eye size={18} />}
            </button>
          </div>
          {message && (
            <div className="error" role="alert">
              {message}
            </div>
          )}
          <button type="submit" className="primary loginButton" disabled={busy}>
            {busy ? (
              <>
                <LoaderCircle className="spin" /> Signing in
              </>
            ) : (
              <>
                Sign in <ArrowRight size={18} />
              </>
            )}
          </button>
          <p className="hint">This password is separate from your Open WebUI login.</p>
        </form>
        <div className="loginBottom">
          <span>Looking for the assistant?</span> <ChatLink />
        </div>
      </section>
      <aside className="art" aria-label="Local deployment illustration">
        <div className="artLabel">
          <i /> Local infrastructure
        </div>
        <Illustration />
        <div className="artFoot">
          <span>LocalAI</span>
          <span>01 / Operations</span>
        </div>
      </aside>
    </main>
  )
}

type Action = ServiceId | Selection

function Confirm({
  action,
  valid,
  cancel,
  approve,
}: {
  action: Action
  valid: boolean
  cancel: () => void
  approve: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    dialog.current?.showModal()
  }, [])
  const change = typeof action === 'object'
  const title = change
    ? `Switch ${action.service === 'llama-cpp' ? 'chat and vision' : 'images and edits'} to ${action.destination.toUpperCase()}`
    : 'Restart ' + names[action]
  return (
    <dialog ref={dialog} aria-labelledby="confirmTitle" onCancel={cancel}>
      <div className="dialogIcon">{change ? <Cpu size={22} /> : <RotateCw size={22} />}</div>
      <h2 id="confirmTitle">{title}?</h2>
      {!valid ? (
        <p role="alert">Status changed. Cancel and review the latest information.</p>
      ) : !change ? (
        <p>
          Any jobs running on this service will be interrupted. Saved chats and files will stay in place.
        </p>
      ) : (
        <p>
          {action.destination === 'gpu'
            ? 'Requests for this workload will send prompts, relevant context and image inputs to the private GPU worker.'
            : 'Ubuntu will process new requests locally. The remote worker stays under your control.'}{' '}
          The other workload will keep its selection. This choice persists after restart.
        </p>
      )}
      <div className="dialogButtons">
        <button className="plain" onClick={cancel}>
          Cancel
        </button>
        <button className="primary" disabled={!valid} onClick={approve}>
          {change ? 'Switch to ' + action.destination.toUpperCase() : title}
        </button>
      </div>
    </dialog>
  )
}

function overviewTitle(
  data: Snapshot | undefined,
  offline: boolean,
  old: boolean,
  busy: Action | 'check' | undefined,
  pending: Audit | false | undefined
) {
  if (offline) return 'Monitoring unavailable'
  if (!data) return 'Loading services…'
  if (typeof busy === 'object') {
    return 'Switching ' + names[busy.service] + ' to ' + busy.destination.toUpperCase() + '…'
  }
  // Another operator session or the terminal can own the change after a reload.
  if (pending && pending.service) {
    return 'Switching ' + names[pending.service] + ' to ' + pending.destination?.toUpperCase() + '…'
  }
  if (busy === 'check') return 'Checking services…'
  if (busy) return 'Restarting ' + names[busy] + '…'
  if (old) return 'Status is out of date'
  if (!data.healthy) return 'Services need attention'
  return data.complete ? 'All systems operational' : 'Enabled services are healthy'
}

function selectionError(error: unknown) {
  if (error instanceof ApiError && error.status === 403) {
    return 'Selection denied. Check the current processor and confirm again.'
  }
  if (error instanceof ApiError && error.status === 409) {
    return 'Processor change blocked by active work. Wait for it to finish before confirming again.'
  }
  return 'Selection unconfirmed. Check Activity and the current processor before trying again.'
}

function Dashboard({ session, leave }: { session: Session; leave: (note?: string) => void }) {
  const [data, setData] = useState<Snapshot>()
  const [updated, setUpdated] = useState(0)
  const [offline, setOffline] = useState(false)
  const [problem, setProblem] = useState('')
  const [actionError, setActionError] = useState('')
  const [notice, setNotice] = useState('')
  const [confirm, setConfirm] = useState<Action>()
  const [busy, setBusy] = useState<Action | 'check'>()
  const [history, setHistory] = useState(false)
  const [now, setNow] = useState(Date.now())
  // Refs close the gap before the next render. An older poll must never
  // overwrite the snapshot obtained after a submitted operation.
  const fetching = useRef<Promise<Snapshot> | null>(null)
  const acting = useRef(false)

  const fail = useCallback(
    (error: unknown) => {
      if (error instanceof ApiError && error.status === 401)
        return leave('Your session expired. Sign in to continue.')
      setProblem(reason(error))
      setOffline(!(error instanceof ApiError) || error.status === 503 || error.status === 409)
    },
    [leave]
  )

  const refresh = useCallback(async () => {
    if (fetching.current || acting.current) return
    fetching.current = request<Snapshot>('status')
    try {
      const value = await fetching.current
      if (acting.current) return
      setData(value)
      setUpdated(Date.now())
      setOffline(false)
      setProblem('')
    } catch (error) {
      if (!acting.current) fail(error)
    } finally {
      fetching.current = null
    }
  }, [fail])

  useEffect(() => {
    void refresh()
  }, [refresh])
  useEffect(() => {
    if (busy) return
    const id = window.setInterval(() => void refresh(), data?.selecting ? 3000 : 20000)
    return () => window.clearInterval(id)
  }, [busy, refresh, data?.selecting])
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 5000)
    return () => window.clearInterval(id)
  }, [])
  useEffect(() => {
    if (!notice) return
    const timer = setTimeout(() => setNotice(''), 8000)
    return () => clearTimeout(timer)
  }, [notice])

  async function perform(action: Action | 'check') {
    if (acting.current) return
    acting.current = true
    setConfirm(undefined)
    setBusy(action)
    setProblem('')
    setActionError('')
    setNotice('')
    try {
      // The runner serializes calls. Wait for a poll already in flight.
      if (fetching.current) await fetching.current
      if (action === 'check') {
        const checked = await request<Snapshot>('check', 'POST', session.csrf, {})
        const current = await request<Snapshot>('status')
        if (checked.healthy) setNotice('All enabled services and routes passed.')
        else setActionError('Some service or routing checks failed. Review the service list below.')
        setData(current)
      } else if (typeof action === 'object') {
        const { service, destination, revision } = action
        await request('processors/' + service + '/select', 'POST', session.csrf, {
          destination,
          revision,
          requestId: crypto.randomUUID(),
        })
        const current = await request<Snapshot>('status')
        setData(current)
        const target = current.services.find(s => s.id === service)
        if (target?.compute?.processor === (destination === 'cpu' ? 'cpu' : 'cuda')) {
          setNotice(names[service] + ' is configured for ' + destination.toUpperCase() + '.')
        } else
          setActionError(
            'The selected processor could not be verified. Review Activity before trying again.'
          )
      } else {
        await request('services/' + action + '/restart', 'POST', session.csrf, {
          requestId: crypto.randomUUID(),
        })
        // Publish the refreshed row, audit history and notice together.
        const current = await request<Snapshot>('status')
        setData(current)
        const target = current.services.find(service => service.id === action)
        if (target?.state === 'ready')
          setNotice(names[action] + ' restarted and passed its readiness check.')
        else setActionError(names[action] + ' is still unavailable. Check the service before retrying.')
      }
      setUpdated(Date.now())
      setNow(Date.now())
      setOffline(false)
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) fail(error)
      else {
        if (typeof action === 'object') {
          // A lost response can still mean the route changed. Refresh without replaying the POST.
          setActionError(selectionError(error))
          const current = await request<Snapshot>('status').catch(() => undefined)
          if (current) {
            setData(current)
            setUpdated(Date.now())
            setNow(Date.now())
            setOffline(false)
          } else setOffline(true)
        } else if (
          (action === 'comfyui' || action === 'llama-cpp') &&
          error instanceof ApiError &&
          error.status === 403
        ) {
          const current = await request<Snapshot>('status').catch(() => undefined)
          const remote = current?.services.find(
            s => s.id === action && s.compute?.location === 'external'
          )
          setActionError(
            !remote
              ? reason(error)
              : remote.compute?.selector || action === 'llama-cpp'
                ? 'Private workers are managed separately. No service was restarted.'
                : 'Image processing is managed on Windows. No service was restarted.'
          )
          if (current) {
            setData(current)
            setUpdated(Date.now())
            setNow(Date.now())
          }
        } else setActionError(reason(error))
        if (
          typeof action !== 'object' &&
          (!(error instanceof ApiError) || [503, 409].includes(error.status))
        )
          setOffline(true)
      }
    } finally {
      acting.current = false
      setBusy(undefined)
    }
  }

  async function logout() {
    try {
      await request('session', 'DELETE', session.csrf)
      leave()
    } catch (error) {
      fail(error)
    }
  }
  const old = !!data && stale(updated, now)
  const pending = data?.selecting && data.events?.find(e => e.op === 'select' && e.result === 'running')
  const paused = !data || offline || old || !!busy || !!data.selecting
  const services = serviceIds.flatMap(id => data?.services.filter(s => s.id === id) || [])
  // Recheck a still-open confirmation against the latest poll.
  const selection =
    typeof confirm === 'object' && selectionFor(services.find(s => s.id === confirm.service))
  const valid =
    !paused &&
    (typeof confirm !== 'object' ||
      (!!selection &&
        confirm.revision === selection.revision &&
        confirm.destination === selection.destination))
  const up = services.filter(s => s.state === 'ready').length
  const title = overviewTitle(data, offline, old, busy, pending)
  const healthy = data && data.healthy && !old && !offline
  const last = data?.events?.find(e => e.op === 'check')
  return (
    <>
      <header>
        <div className="wrap top">
          <Brand />
          <div className="actions">
            <ChatLink />
            <span className="divider" />
            <button className="signout" onClick={logout} aria-label="Sign out">
              <LogOut size={17} /> <span>Sign out</span>
            </button>
          </div>
        </div>
      </header>
      <main className="wrap content">
        <div className="intro">
          <div>
            <div className="eyebrow">
              <span className="led" /> Local{' '}
              {data?.mode === 'dev'
                ? 'development'
                : data?.mode === 'restore'
                  ? 'restore'
                  : 'deployment'}
            </div>
            <h1>Service overview</h1>
          </div>
          <button className="primary" onClick={() => void perform('check')} disabled={paused}>
            {busy === 'check' ? <LoaderCircle size={17} className="spin" /> : <Activity size={18} />} Run
            health check
          </button>
        </div>
        <section className={'overview ' + (healthy ? '' : 'warn')} aria-live="polite">
          <div className="summary">
            <span className="bigStatus">
              {busy || pending || (!data && !offline) ? (
                <LoaderCircle className="spin" />
              ) : healthy ? (
                <CheckCircle2 />
              ) : (
                <CircleAlert />
              )}
            </span>
            <div>
              <h2>{title}</h2>
              <p>
                {pending
                  ? 'Waiting for Ubuntu to verify the new route.'
                  : data
                    ? `${up} of ${services.length} services ready`
                    : 'Connecting to the Linux runner'}
              </p>
            </div>
          </div>
          <div className="measure">
            <span>Last health check</span>
            <strong>{last ? observedTime(last.started, now) : 'No checks yet'}</strong>
          </div>
          <div className="measure">
            <span>Last updated</span>
            <strong>{data ? observedTime(data.checkedAt, now) : 'Connecting…'}</strong>
          </div>
        </section>
        {problem && (
          <div className="alert" role="alert">
            <CircleAlert size={18} />
            {problem}
            <button onClick={() => void refresh()}>Retry</button>
          </div>
        )}
        {actionError && !problem && (
          <div className="alert" role="alert">
            <CircleAlert size={18} />
            {actionError}
            <button aria-label="Dismiss" onClick={() => setActionError('')}>
              <X size={18} />
            </button>
          </div>
        )}
        {notice && (
          <div className="notice" role="status">
            <Check size={18} />
            {notice}
            <button aria-label="Dismiss" onClick={() => setNotice('')}>
              <X size={18} />
            </button>
          </div>
        )}
        {!history && (
          <Processing services={services} stale={old || offline} paused={paused} select={setConfirm} />
        )}
        <div className="tabs">
          <div>
            <button aria-pressed={!history} onClick={() => setHistory(false)}>
              Services <span>{data ? services.length : '–'}</span>
            </button>
            <button aria-pressed={history} onClick={() => setHistory(true)}>
              Activity
            </button>
          </div>
          <span className="interval">
            <Clock3 size={14} />
            {pending
              ? 'Following processor change'
              : busy
                ? 'Updating after operation'
                : 'Refreshes every 20s'}
          </span>
        </div>
        {history ? (
          <History events={data?.events || []} />
        ) : !data || pending ? (
          <div role="status" className="empty">
            {offline ? <CircleAlert /> : <LoaderCircle className="spin" />}
            {title}
          </div>
        ) : (
          <ServiceTable
            services={services}
            now={now}
            stale={old || offline}
            paused={paused}
            restarting={typeof busy === 'string' && busy !== 'check' ? busy : undefined}
            onRestart={setConfirm}
          />
        )}
        <footer>
          LocalAI Operations <span>Ubuntu · Docker Compose</span>
        </footer>
      </main>
      {confirm && (
        <Confirm
          action={confirm}
          valid={valid}
          cancel={() => setConfirm(undefined)}
          approve={() => void perform(confirm)}
        />
      )}
    </>
  )
}

function App() {
  const [session, setSession] = useState<Session | null>()
  const [note, setNote] = useState('')
  const leave = useCallback((message = '') => {
    setNote(message)
    setSession(null)
  }, [])
  useEffect(() => {
    request<Session>('session')
      .then(setSession)
      .catch(() => leave())
  }, [leave])
  if (session === undefined)
    return (
      <div className="empty">
        <LoaderCircle className="spin" />
        Connecting…
      </div>
    )
  return session ? (
    <Dashboard session={session} leave={leave} />
  ) : (
    <SignIn note={note} enter={setSession} />
  )
}

createRoot(document.getElementById('root')!).render(<App />)
