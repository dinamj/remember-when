// Typed client for the FastAPI backend (backend/). In dev, Vite forwards /api to port 8000.

const BASE = '/api'

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

/** GET `/api${path}` and parse the JSON body. Throws ApiError on a non-2xx answer. */
export async function getJSON<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(BASE + path, { ...init, headers: { Accept: 'application/json', ...init?.headers } })
  if (!res.ok) throw new ApiError(res.status, `${res.status} ${res.statusText} for ${BASE + path}`)
  return (await res.json()) as T
}

export type Health = { ok: boolean; version: string; db: string }

export function health(): Promise<Health> {
  return getJSON<Health>('/health')
}
