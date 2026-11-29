// No layout shift: screens open with what is already known instead of a skeleton that has to guess.
//  - In memory, for this page load: the last answer per day (the day, its build, my photos) and the list of days. A
//    screen opened again (Your days → Room → Build → Room) shows them at once and refreshes them in the background.
//    Signed photo URLs in them are at most an hour old, as before (steadyUrl keeps them 45 min). Cleared on sign out.
//  - Saved in the browser (localStorage): the genres (the same for everyone) and per day a few facts about the Room's
//    layout (RoomShape), so even a fresh page load draws the Room's skeleton in the right shape. No URLs in there.
import { getGenres, type BuildJob, type Day, type Genre, type MyDay, type Photo } from './api.ts'

const mem = {
  days: new Map<string, Day>(),
  builds: new Map<string, BuildJob | null>(),
  photos: new Map<string, Photo[]>(),
  list: null as MyDay[] | null,
}

export const cachedDay = (id: string): Day | null => mem.days.get(id) ?? null
export const cacheDay = (d: Day) => void mem.days.set(d.id, d)
/** undefined: never loaded; null: the day has no build */
export const cachedBuild = (dayId: string): BuildJob | null | undefined => mem.builds.get(dayId)
export const cacheBuild = (dayId: string, job: BuildJob | null) => void mem.builds.set(dayId, job)
export const cachedPhotos = (dayId: string, person: string): Photo[] | null => mem.photos.get(dayId + '/' + person) ?? null
export const cachePhotos = (dayId: string, person: string, list: Photo[]) => void mem.photos.set(dayId + '/' + person, list)
export const cachedDayList = (): MyDay[] | null => mem.list
export const cacheDayList = (list: MyDay[]) => void (mem.list = list)

/** Sign out (session.ts): the next login mustn't see this one's days. */
export function clearCache() {
  mem.days.clear()
  mem.builds.clear()
  mem.photos.clear()
  mem.list = null
  try {
    for (const k of Object.keys(localStorage)) if (k.startsWith(SHAPE_KEY)) localStorage.removeItem(k)
    localStorage.removeItem('rw.avatar')   // AccountMenu's stand-in while the app starts
  } catch {
    /* private mode */
  }
}

// ---------------------------------------------------------------- saved in the browser

function load<T>(key: string): T | null {
  try {
    const raw = localStorage.getItem(key)
    return raw ? (JSON.parse(raw) as T) : null
  } catch {
    return null
  }
}

function save(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value))
  } catch {
    /* private mode or full: the skeleton guesses */
  }
}

const GENRES_KEY = 'rw.genres'
let genresAsked: Promise<Genre[]> | null = null

/** The narrator styles: the saved copy at once, the API's answer when it comes (asked once per page load). */
export const savedGenres = (): Genre[] => load<Genre[]>(GENRES_KEY) ?? []

export function fetchGenres(): Promise<Genre[]> {
  genresAsked ??= getGenres().then(
    (g) => {
      save(GENRES_KEY, g)
      return g
    },
    (err) => {
      genresAsked = null
      throw err
    },
  )
  return genresAsked
}

const SHAPE_KEY = 'rw.room.'

/** What the Room's skeleton needs to have the real Room's shape (Room.tsx writes it on every visit). */
export type RoomShape = {
  title: string
  /** "Ben": the whoami line and "Your photos, Ben" */
  me: string
  host: boolean
  built: boolean
  /** the host's invite card is there */
  invite: boolean
  genre: string
  people: number
  myPhotos: number
  /** my photos without time or place: the warning box */
  missing: number
  /** "7 photos · 09:20 to 21:04" beside "Your photos" (its length decides whether the header wraps) */
  photoLine: string
  /** the texts whose length sets their height; hostNote follows "You are Ben, the host." */
  hostNote: string
  /** beside "Narrator" */
  narratorNote: string
  /** the episode's narrator, whose chip gets a dashed outline when another one is picked; '' before an episode */
  episodeGenre: string
  guestNote: string
}

export const roomShape = (dayId: string): RoomShape | null => load<RoomShape>(SHAPE_KEY + dayId)

export function rememberRoomShape(dayId: string, shape: Partial<RoomShape>) {
  const was = roomShape(dayId)
  save(SHAPE_KEY + dayId, { ...was, ...shape })
}
