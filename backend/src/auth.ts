import { randomBytes, scrypt, timingSafeEqual } from 'node:crypto'

export const token = () => randomBytes(32).toString('hex')

export function passwordVerifier(record: string) {
  const matched = /^scrypt:32768:8:1:([A-Za-z0-9+/]{22}==):([A-Za-z0-9+/]{86}==)$/.exec(record.trim())
  if (!matched) throw new Error('Invalid operator credential')
  const salt = Buffer.from(matched[1]!, 'base64')
  const expected = Buffer.from(matched[2]!, 'base64')
  return (password: string) =>
    new Promise<boolean>((resolve, reject) => {
      scrypt(password, salt, 64, { N: 32768, r: 8, p: 1, maxmem: 64 * 1024 * 1024 }, (err, derived) =>
        err ? reject(err) : resolve(timingSafeEqual(derived, expected))
      )
    })
}

export function equalToken(supplied: unknown, expected: string) {
  return (
    typeof supplied === 'string' &&
    /^[0-9a-f]{64}$/.test(supplied) &&
    timingSafeEqual(Buffer.from(supplied), Buffer.from(expected))
  )
}

export const cookieName = '__Host-localai-ops'
export const lifetime = 60 * 60
export const cookie = (value: string) =>
  `${cookieName}=${value}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=${value ? lifetime : 0}`

export function sessionId(header?: string) {
  const cookies = (header || '')
    .split(';')
    .map(s => s.trim())
    .filter(s => s.startsWith(cookieName + '='))
  if (cookies.length !== 1) return ''
  return cookies[0]!.slice(cookieName.length + 1)
}
