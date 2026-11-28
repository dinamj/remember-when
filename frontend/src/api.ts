// Typed client for the FastAPI backend (backend/). In dev, Vite forwards /api to port 8000.

const BASE = '/api'

export class ApiError extends Error {
  status: number
  /** FastAPI's `detail` when it is an object (e.g. the estimate on a refused build) */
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

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(BASE + path, { ...init, headers: { Accept: 'application/json', ...init?.headers } })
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
  consent: boolean
  photo_count: number
}

export type Day = {
  id: string
  name: string
  /** YYYY-MM-DD */
  date: string
  genre: GenreId
  host_person: string | null
  people: Person[]
  /** genres with a built episode (out/episode-<genre>.json), so the room can offer "Watch" */
  built_genres: GenreId[]
  /** only from the Berlin import, when the cached results are missing */
  warning?: string
}

export type Photo = {
  /** <person>/<file name> */
  id: string
  person_id: string
  /** path inside the day folder, e.g. photos/ben/IMG_1.jpg */
  file: string
  /** served by the API, for thumbnails */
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
}

export type BuildStepKey = 'places' | 'names' | 'route' | 'map' | 'sortout' | 'faces' | 'describe' | 'venue' | 'script' | 'awards' | 'export'

/** One step of the estimate: paid steps (describe, venue, script, awards) cost `cost` USD for `calls` uncached calls. */
export type EstimateStep = { key: BuildStepKey; label: string; paid: boolean; cached: boolean; calls: number; cost: number }

export type Estimate = {
  genre: GenreId
  photos: number
  places: number
  steps: EstimateStep[]
  /** USD; 0 = everything is cached, the build is free */
  total: number
  paid: boolean
  warnings: string[]
}

export type BuildStepStatus = 'pending' | 'running' | 'done' | 'error' | 'skipped'
export type BuildStep = { key: BuildStepKey; label: string; status: BuildStepStatus; detail: string; cost: number }

export type BuildJob = {
  id: string
  day_id: string
  status: 'queued' | 'running' | 'done' | 'error'
  error: string | null
  genre: GenreId
  /** a confirmed paid build (runs with Gemini calls allowed) */
  paid: boolean
  steps: BuildStep[]
  /** USD spent so far */
  cost_so_far: number
  /** how long the build took, once finished */
  seconds: number | null
  created_at: string
  updated_at: string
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

export function getDay(id: string): Promise<Day> {
  return getJSON<Day>(day(id))
}

export function updateDay(id: string, changes: Partial<Pick<Day, 'name' | 'date' | 'genre'>>): Promise<Day> {
  return sendJSON<Day>('PATCH', day(id), changes)
}

export function addPerson(dayId: string, p: NewPerson): Promise<Person> {
  const form = new FormData()
  form.set('name', p.name)
  form.set('pronouns', p.pronouns)
  form.set('color', p.color)
  form.set('consent', String(p.consent))
  form.set('host', String(p.host))
  if (p.selfie) form.set('selfie', p.selfie)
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

/** URL of a file in the day folder (photos/..., selfies/<id>.jpg). */
export function fileUrl(dayId: string, path: string): string {
  return `${BASE}${day(dayId)}/files/${path}`
}

export function importBerlin(): Promise<Day> {
  return request<Day>('/days/import/berlin', { method: 'POST' })
}

export function getEstimate(dayId: string): Promise<Estimate> {
  return request<Estimate>(`${day(dayId)}/build/estimate`, { method: 'POST' })
}

/** Start the build. A paid build (estimate > $0) needs confirmPaid, or the API answers 409 with the estimate in `detail`. */
export function startBuild(dayId: string, confirmPaid = false): Promise<BuildJob> {
  return sendJSON<BuildJob>('POST', `${day(dayId)}/build`, { confirm_paid: confirmPaid })
}

/** The day's latest build, or null when it was never built. */
export function getBuild(dayId: string): Promise<BuildJob | null> {
  return getJSON<BuildJob | null>(`${day(dayId)}/build`)
}

export function getEpisode(dayId: string, genre?: GenreId): Promise<Episode> {
  const q = genre ? `?genre=${encodeURIComponent(genre)}` : ''
  return getJSON<Episode>(`${day(dayId)}/episode${q}`)
}
