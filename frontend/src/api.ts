export class ApiError extends Error {
  constructor(public readonly status: number) {
    super('Request failed')
  }
}

export async function request<T>(path: string, method = 'GET', csrf = '', body?: unknown): Promise<T> {
  const headers: Record<string, string> = {}
  if (csrf) headers['x-csrf-token'] = csrf
  if (body !== undefined) headers['content-type'] = 'application/json'
  const response = await fetch('/api/' + path, {
    method,
    headers,
    credentials: 'same-origin',
    cache: 'no-store',
    redirect: 'error',
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: AbortSignal.timeout(path.endsWith('/restart') || path.endsWith('/select') ? 700000 : 60000),
  })
  if (!response.ok) throw new ApiError(response.status)
  return response.status === 204 ? (undefined as T) : ((await response.json()) as T)
}

export function reason(error: unknown) {
  if (error instanceof ApiError) {
    if (error.status === 409) return 'Another operation is running. Wait for the next status update.'
    if (error.status === 429) return 'Too many login attempts. Try again in one minute.'
    if (error.status === 403) return 'The security check failed. Refresh this page and sign in again.'
    if (error.status === 502)
      return 'The operation could not be verified. Check the service before retrying.'
  }
  return 'The operations runner is unavailable. Recovery controls are paused.'
}
