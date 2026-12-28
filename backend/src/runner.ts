import { createConnection } from 'node:net'

export const recoverable = ['open-webui', 'llama-cpp', 'comfyui', 'searxng'] as const
export type Service = (typeof recoverable)[number]
export type Command =
  | { op: 'ping' | 'status' | 'check' }
  | { op: 'restart'; service: Service; requestId: string }
  | {
      op: 'select'
      service: 'llama-cpp' | 'comfyui'
      destination: 'cpu' | 'gpu'
      revision: string
      requestId: string
    }
export type Result =
  | { ok: true; status?: unknown }
  | { ok: false; error: 'busy' | 'denied' | 'operation_failed' | 'unavailable' }
export type Runner = (command: Command) => Promise<Result>

// A client timeout ends this wait. The guest can still be recording the
// result, so callers must consult status before attempting another action.
const timeoutMs: Record<Command['op'], number> = {
  ping: 2_200,
  status: 55_000,
  check: 55_000,
  restart: 690_000,
  select: 690_000,
}

export const socketRunner: Runner = command =>
  new Promise(resolve => {
    // Only selection uses the restricted selector. The other socket has a
    // different allowlist and cannot switch processors.
    const socket = createConnection(
      command.op === 'select' ? '/run/operations/selector.sock' : '/run/operations/runner.sock'
    )
    let line = ''
    const finish = (value: Result) => {
      clearTimeout(timer)
      socket.destroy()
      resolve(value)
    }
    const unavailable = () => finish({ ok: false, error: 'unavailable' })
    const timer = setTimeout(unavailable, timeoutMs[command.op])
    socket.setEncoding('utf8')
    socket.once('connect', () => socket.write(JSON.stringify(command) + '\n'))
    socket.once('error', unavailable)
    socket.once('end', unavailable)
    socket.on('data', (chunk: string) => {
      // A single newline-delimited reply may arrive in multiple socket reads.
      line += chunk
      if (line.length > 32768) return unavailable()
      if (!line.includes('\n')) return
      try {
        const parsed = JSON.parse(line)
        if (parsed?.ok === true) return finish({ ok: true, status: parsed.status })
        if (parsed?.ok === false && ['busy', 'denied', 'operation_failed'].includes(parsed.error)) {
          return finish({ ok: false, error: parsed.error })
        }
      } catch {
        /* reject incomplete or malformed replies */
      }
      unavailable()
    })
  })
