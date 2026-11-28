// Typed client for the FastAPI backend (backend/). In dev, Vite forwards /api to port 8000.

const BASE = '/api'

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

/** The readable message of a failed answer: FastAPI's `detail` (a string, or a list of validation errors). */
async function errorFrom(res: Response, path: string): Promise<ApiError> {
  let message = `${res.status} ${res.statusText} for ${BASE + path}`
  try {
    const body = await res.json()
    const detail = body?.detail
    if (typeof detail === 'string') message = detail
    else if (Array.isArray(detail) && detail.length)
      message = detail.map((d: { loc?: unknown[]; msg?: string }) => `${(d.loc ?? []).slice(-1)[0] ?? ''}: ${d.msg ?? ''}`).join('; ')
  } catch {
    // not JSON: keep the status line
  }
  return new ApiError(res.status, message)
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
