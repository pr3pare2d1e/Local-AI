import Fastify, { type FastifyReply, type FastifyRequest } from 'fastify'
import { cookie, equalToken, lifetime, passwordVerifier, sessionId, token } from './auth.js'
import { recoverable, type Runner, type Service, type Command } from './runner.js'

type Session = { csrf: string; expires: number }
type Settings = { origin: string; passwordHash: string; run: Runner; clock?: () => number }
const requestId = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
const error = (reply: FastifyReply, status: number, code: string) =>
  reply.code(status).send({ error: code })

// Reject extra fields before constructing a command for the privileged runner.
// Neither the operator's session nor the original request body crosses the socket.
function exact(value: unknown, keys: string[]): value is Record<string, string> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false
  return (
    Object.keys(value).length === keys.length &&
    keys.every(k => Object.hasOwn(value, k) && typeof (value as Record<string, unknown>)[k] === 'string')
  )
}

export function createServer({ origin, passwordHash, run, clock = Date.now }: Settings) {
  const url = new URL(origin)
  if (url.origin !== origin || url.hostname !== 'platform.localhost' || url.protocol !== 'http:') {
    throw new Error('Invalid platform origin')
  }
  const verify = passwordVerifier(passwordHash)
  const app = Fastify({
    logger: false,
    bodyLimit: 1024,
    requestTimeout: 15000,
    connectionTimeout: 720000,
    keepAliveTimeout: 5000,
    trustProxy: false,
    exposeHeadRoutes: false,
  })
  // Operator sessions belong to this API process and expire on restart.
  const sessions = new Map<string, Session>()
  const attempts: number[] = []
  let changing = false
  app.setErrorHandler((err, _req, reply) => {
    const status = (err as { statusCode?: number }).statusCode
    return error(reply, status && status >= 400 && status < 500 ? status : 500, 'request_failed')
  })
  app.setNotFoundHandler((_request, reply) => error(reply, 404, 'not_found'))

  function session(req: FastifyRequest) {
    const id = sessionId(req.headers.cookie)
    const record = sessions.get(id)
    if (record && record.expires > clock()) return record
    sessions.delete(id)
    return undefined
  }

  app.addHook('onRequest', async (req, reply) => {
    reply.header('cache-control', 'no-store').header('x-content-type-options', 'nosniff')
    if (req.method === 'GET' && ['/health/live', '/health/ready'].includes(req.url)) return
    if (
      req.headers.host !== url.host ||
      (req.headers.origin && req.headers.origin !== origin) ||
      (req.method !== 'GET' && req.headers.origin !== origin)
    )
      return error(reply, 403, 'wrong_origin')
    if (req.url.includes('?')) return error(reply, 400, 'invalid_request')
    if (req.method === 'POST' && req.url === '/session') return
    const current = session(req)
    if (!current) return error(reply, 401, 'sign_in')
    if (req.method !== 'GET' && !equalToken(req.headers['x-csrf-token'], current.csrf)) {
      return error(reply, 403, 'invalid_token')
    }
  })

  app.get('/health/live', async () => ({ live: true }))
  app.get('/health/ready', async (_req, reply) => {
    const result = await run({ op: 'ping' })
    return reply.code(result.ok ? 200 : 503).send({ ready: result.ok })
  })

  app.post('/session', async (req, reply) => {
    const now = clock()
    while (attempts.length && attempts[0]! < now - 60000) attempts.shift()
    if (attempts.length >= 5) return error(reply.header('retry-after', '60'), 429, 'rate_limited')
    attempts.push(now)
    if (
      !exact(req.body, ['password']) ||
      Buffer.byteLength(req.body.password!) > 64 ||
      !(await verify(req.body.password!))
    )
      return error(reply, 401, 'invalid_password')
    attempts.length = 0
    const id = token()
    const record = { csrf: token(), expires: clock() + lifetime * 1000 }
    sessions.delete(sessionId(req.headers.cookie))
    for (const [key, value] of sessions) if (value.expires <= now) sessions.delete(key)
    if (sessions.size >= 12) sessions.delete(sessions.keys().next().value!)
    sessions.set(id, record)
    return reply.header('set-cookie', cookie(id)).send(record)
  })
  app.get('/session', async req => session(req))
  app.delete('/session', async (req, reply) => {
    sessions.delete(sessionId(req.headers.cookie))
    return reply.header('set-cookie', cookie('')).code(204).send()
  })

  async function operation(command: Command, reply: FastifyReply) {
    // Checks write audit events too. Leave status reads available while
    // the separate selector is busy so a reloaded dashboard can follow it.
    const mutable = command.op === 'restart' || command.op === 'check' || command.op === 'select'
    if (mutable && changing) return error(reply, 409, 'busy')
    if (mutable) changing = true
    try {
      const result = await run(command)
      if (!result.ok) {
        return error(
          reply,
          { denied: 403, busy: 409, unavailable: 503, operation_failed: 502 }[result.error],
          result.error
        )
      }
      return reply.send(
        command.op === 'restart' || command.op === 'select'
          ? { ok: true, service: command.service }
          : result.status
      )
    } finally {
      if (mutable) changing = false
    }
  }
  app.get('/status', async (_req, reply) => operation({ op: 'status' }, reply))
  app.post('/check', async (req, reply) => {
    if (!exact(req.body, [])) return error(reply, 400, 'invalid_request')
    return operation({ op: 'check' }, reply)
  })
  app.post<{ Params: { service: string } }>('/services/:service/restart', async (req, reply) => {
    const service = req.params.service as Service
    if (
      !recoverable.includes(service) ||
      !exact(req.body, ['requestId']) ||
      !requestId.test(req.body.requestId!)
    ) {
      return error(reply, 400, 'invalid_request')
    }
    return operation({ op: 'restart', service, requestId: req.body.requestId! }, reply)
  })
  app.post<{ Params: { service: string } }>('/processors/:service/select', async (req, reply) => {
    const { service } = req.params
    if (
      (service !== 'llama-cpp' && service !== 'comfyui') ||
      !exact(req.body, ['requestId', 'destination', 'revision']) ||
      !requestId.test(req.body.requestId!) ||
      !/^[0-9a-f]{64}$/.test(req.body.revision!) ||
      (req.body.destination !== 'cpu' && req.body.destination !== 'gpu')
    ) {
      return error(reply, 400, 'invalid_request')
    }
    return operation(
      {
        op: 'select',
        service,
        requestId: req.body.requestId!,
        revision: req.body.revision!,
        destination: req.body.destination,
      },
      reply
    )
  })
  return app
}
