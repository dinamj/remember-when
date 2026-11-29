// Typed client for the FastAPI backend (backend/). In dev, Vite forwards /api to port 8000.
// Supabase backend: every call carries the login's access token (session.ts); on a 401 the token is refreshed once,
// and a second 401 means signed out: the app shows the landing page.

import { accessToken, refreshedToken, sessionRefused, supabaseMode } from './session.ts'

const BASE = '/api'

export class ApiError extends Error {
  status: number
  /** FastAPI's `detail` when it is an object (e.g. the running job when a build is already going) */
  detail: unknown
  constructor(status: number, message: string, detail?: unknown) {
    super(message)
    this.status = status
    this.detail = detail
  }
}

/** The readable message of a failed answer: FastAPI's `detail` (a string, or a list of validation errors). */
async function errorFrom(res: Response, path: string): Promise<ApiError> {
  let message = `${res.status} ${res.statusText} for ${BASE + path}`
  let detail: unknown
  try {
    const body = await res.json()
    detail = body?.detail
    if (typeof detail === 'string') message = detail
    else if (Array.isArray(detail) && detail.length)
      message = detail.map((d: { loc?: unknown[]; msg?: string }) => `${(d.loc ?? []).slice(-1)[0] ?? ''}: ${d.msg ?? ''}`).join('; ')
    else if (detail && typeof detail === 'object' && typeof (detail as { message?: unknown }).message === 'string')
      message = (detail as { message: string }).message
  } catch {
    // not JSON: keep the status line
  }
  return new ApiError(res.status, message, detail)
}

async function send(path: string, init: RequestInit | undefined, token: string | null): Promise<Response> {
  const headers: Record<string, string> = { Accept: 'application/json', ...(init?.headers as Record<string, string> | undefined) }
  if (token) headers.Authorization = `Bearer ${token}`
  return fetch(BASE + path, { ...init, headers })
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res = await send(path, init, await accessToken())
  if (res.status === 401 && supabaseMode()) {
    // the token ran out or was revoked: one refresh. Still 401 (signed out elsewhere, or an anonymous login, which the
    // API refuses): the landing page replaces the screen, so the polling screens stop instead of retrying.
    const token = await refreshedToken()
    if (token) res = await send(path, init, token)
    if (res.status === 401) {
      await sessionRefused()
      throw new ApiError(401, 'Sign in again to continue.')
    }
  }
  if (!res.ok) throw await errorFrom(res, path)
  return (await res.json()) as T
}

/** GET `/api${path}` and parse the JSON body. Throws ApiError on a non-2xx answer. */
export function getJSON<T>(path: string, init?: RequestInit): Promise<T> {
  return request<T>(path, init)
}

function sendJSON<T>(method: string, path: string, body: unknown): Promise<T> {
  return request<T>(path, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
}

function sendForm<T>(path: string, form: FormData): Promise<T> {
  return request<T>(path, { method: 'POST', body: form })
}

const day = (id: string) => `/days/${encodeURIComponent(id)}`

// ------------------------------------------------------------------ types

export type Health = { ok: boolean; version: string; db: string }

/** A people-palette colour: `hex` fills the avatar, `ink` is the text on it. */
export type PaletteColor = { name: string; hex: string; ink: string }

export type GenreId = 'nature' | 'true-crime' | 'reality' | 'sports' | 'fairy-tale'
export type Genre = { id: GenreId; title: string; short: string; blurb: string }

export type Person = {
  id: string
  name: string
  pronouns: string | null
  /** people-palette name */
  color: string
  has_selfie: boolean
  /** the selfie to show (members only; a signed URL on Supabase, valid for an hour), null when there is none */
  selfie_url: string | null
  consent: boolean
  photo_count: number
}

export type Day = {
  id: string
  name: string
  /** YYYY-MM-DD */
  date: string
  /** the narrator of the next build: the host picks it, also after a build */
  genre: GenreId
  host_person: string | null
  people: Person[]
  /** a build finished (or the day came with its episode) */
  built: boolean
  /** the day's episode (out/episode-<episode_genre>.json) is there, so the room can offer "Watch" */
  has_episode: boolean
  /** the narrator of the episode to watch (the last build's); differs from genre after the host picked another one.
   *  null without an episode. Not sent by an older API. */
  episode_genre?: GenreId | null
  /** Supabase backend: the caller's own person (null before joining); local backend: not sent (me.ts remembers it) */
  me?: string | null
  /** Supabase backend: the caller created the day, so they may change and build it */
  is_host?: boolean
  /** Supabase backend, host only: the secret in the invite link (/d/<id>/join?t=<token>) */
  invite_token?: string
}

/** A day in "Your days" on the Home screen (GET /api/days). */
export type MyDay = {
  id: string
  name: string
  /** YYYY-MM-DD */
  date: string
  /** an episode is there to watch */
  built: boolean
  /** Supabase backend: the caller created the day; local backend: null (me.ts remembers it) */
  is_host: boolean | null
}

export type Photo = {
  /** <person>/<file name> */
  id: string
  person_id: string
  /** path inside the day folder, e.g. photos/ben/IMG_1.jpg */
  file: string
  /** served by the API, for thumbnails: the file route (local) or a signed URL, valid for an hour (Supabase) */
  url: string
  /** ISO time with offset, or null when the photo has none */
  taken_at: string | null
  lat: number | null
  lng: number | null
  has_time: boolean
  has_place: boolean
}

export type Upload = { added: Photo[]; skipped: { file: string; reason: string }[] }

export type NewPerson = {
  name: string
  /** free text; empty = none given */
  pronouns: string
  color: string
  consent: boolean
  /** this browser created the day */
  host: boolean
  selfie?: File | null
  /** the invite token from the join link (Supabase backend) */
  t?: string | null
}

export type BuildStepKey = 'places' | 'names' | 'route' | 'map' | 'sortout' | 'faces' | 'describe' | 'venue' | 'facts' | 'script' | 'awards' | 'export'

export type BuildStepStatus = 'pending' | 'running' | 'done' | 'error' | 'skipped'
export type BuildStep = { key: BuildStepKey; label: string; status: BuildStepStatus; detail: string }

export type BuildJob = {
  id: string
  day_id: string
  status: 'queued' | 'running' | 'done' | 'error'
  error: string | null
  genre: GenreId
  steps: BuildStep[]
  /** how long the build took, once finished */
  seconds: number | null
  created_at: string
  updated_at: string
}

/** What a build would do (POST /build/estimate). Costs stay in the server log; the UI only uses these fields. */
export type BuildEstimate = {
  /** the build makes paid calls: it uses one of the login's paid builds */
  paid: boolean
  /** paid builds per login (3) */
  build_limit: number
  /** paid builds this login may still start; null when not capped (local backend, an unlimited login) */
  builds_left: number | null
}

/** A photo in the episode file, with `url` added by the API. */
export type EpisodePhoto = { id: string; file: string; url: string; by: string; time: string; place: string | null; [k: string]: unknown }

/** The episode file. Loose for now; the player (step 5) types the rest. */
export type Episode = {
  version: number
  day: { title: string; date: string; genre: GenreId; genre_name: string; from: string; to: string; narration_seconds: number }
  photos: EpisodePhoto[]
  [k: string]: unknown
}

// ------------------------------------------------------------------ calls

export function health(): Promise<Health> {
  return getJSON<Health>('/health')
}

export function getPalette(): Promise<PaletteColor[]> {
  return getJSON<PaletteColor[]>('/palette')
}

export function getGenres(): Promise<Genre[]> {
  return getJSON<Genre[]>('/genres')
}

export function createDay(name: string, date: string): Promise<Day> {
  return sendJSON<Day>('POST', '/days', { name, date })
}

/** The caller's days, newest first: as host or person (Supabase backend); every day (local backend, no logins). */
export function listMyDays(): Promise<MyDay[]> {
  return getJSON<MyDay[]>('/days')
}

/** t: the invite token, so the join screen can show the day before joining (Supabase backend). */
export function getDay(id: string, t?: string | null): Promise<Day> {
  return getJSON<Day>(day(id) + (t ? `?t=${encodeURIComponent(t)}` : ''))
}

export function updateDay(id: string, changes: Partial<Pick<Day, 'name' | 'date' | 'genre'>>): Promise<Day> {
  return sendJSON<Day>('PATCH', day(id), changes)
}

/** The host deletes the day for good: everyone's photos, selfies and the episode (both Storage buckets) and all its
 *  rows. 409 while a build runs. files_deleted false: the day is gone, but files were left over (the server log says). */
export function deleteDay(id: string): Promise<{ id: string; files_deleted: boolean }> {
  return request<{ id: string; files_deleted: boolean }>(day(id), { method: 'DELETE' })
}

/** Removes someone from the day for good: their photos (rows, files, small copies) and selfie. The host removes
 *  anyone but their own person; a guest only themselves (leaving the day). 409 while a build runs, and for the host's
 *  own person (the host deletes the day instead). files_deleted false: files were left over (the server log says). */
export function removePerson(dayId: string, personId: string): Promise<{ id: string; files_deleted: boolean }> {
  return request<{ id: string; files_deleted: boolean }>(`${day(dayId)}/people/${encodeURIComponent(personId)}`, { method: 'DELETE' })
}

export function addPerson(dayId: string, p: NewPerson): Promise<Person> {
  const form = new FormData()
  form.set('name', p.name)
  form.set('pronouns', p.pronouns)
  form.set('color', p.color)
  form.set('consent', String(p.consent))
  form.set('host', String(p.host))
  if (p.selfie) form.set('selfie', p.selfie)
  if (p.t) form.set('t', p.t)
  return sendForm<Person>(`${day(dayId)}/people`, form)
}

export function uploadPhotos(dayId: string, personId: string, files: File[]): Promise<Upload> {
  const form = new FormData()
  files.forEach((f) => form.append('files', f))
  return sendForm<Upload>(`${day(dayId)}/people/${encodeURIComponent(personId)}/photos`, form)
}

export function getPhotos(dayId: string, person?: string): Promise<Photo[]> {
  const q = person ? `?person=${encodeURIComponent(person)}` : ''
  return getJSON<Photo[]>(`${day(dayId)}/photos${q}`)
}

/** Start the build of the day's genre. The host's Build button is the confirmation the API asks for before Gemini
 *  calls (confirm_paid); the UI never shows costs, the server log does. 409 when a build
 *  is already running (the job in `detail`). 429 when the login has used its paid builds (`detail.code` "build_limit",
 *  the message says so). */
export function startBuild(dayId: string): Promise<BuildJob> {
  return sendJSON<BuildJob>('POST', `${day(dayId)}/build`, { confirm_paid: true })
}

/** What a build would do now (host only): whether it uses one of the login's paid builds, and how many are left.
 *  Downloads the day on the server, so it takes a moment. */
export function estimateBuild(dayId: string): Promise<BuildEstimate> {
  return sendJSON<BuildEstimate>('POST', `${day(dayId)}/build/estimate`, {})
}

/** The day's latest build, or null when it was never built. */
export function getBuild(dayId: string): Promise<BuildJob | null> {
  return getJSON<BuildJob | null>(`${day(dayId)}/build`)
}

/** The day's episode, in the day's genre. */
export function getEpisode(dayId: string): Promise<Episode> {
  return getJSON<Episode>(`${day(dayId)}/episode`)
}

/** The day's map (services/basemap.py), or null when the build made none (404). */
export async function getDayMap<T>(dayId: string): Promise<T | null> {
  try {
    return await getJSON<T>(`${day(dayId)}/map`)
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) return null
    throw err
  }
}

// ------------------------------------------------------------------ signed URLs
// On Supabase every answer signs its URLs anew (a new token each time), so the same photo comes back under a new URL
// on every poll. To keep the browser's image cache (and avoid flicker), a URL is kept per file until it is
// KEEP_MS old; the signed URLs stay valid for an hour (backend/files.py SIGNED_SECONDS).
const KEEP_MS = 45 * 60 * 1000
const kept = new Map<string, { url: string; at: number }>()

/** The URL to show for a file: the one handed out earlier while it is fresh enough, else this one. */
export function steadyUrl(key: string, url: string): string
export function steadyUrl(key: string, url: string | null): string | null
export function steadyUrl(key: string, url: string | null): string | null {
  if (!url || !supabaseMode()) return url
  const now = Date.now(), had = kept.get(key)
  if (had && now - had.at < KEEP_MS) return had.url
  kept.set(key, { url, at: now })
  return url
}
