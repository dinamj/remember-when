// What the "Your days" cards show on top, from what the API already gives (no new route):
// - a built day: a still of its main place's diorama (the scene layout in the episode), drawn in the browser
//   (three/dayCover.ts). The main place has the most photos; a tie goes to the longest stay.
// - not built yet: the day's first photo (by time taken).
// - no photos either, or something failed: the lake example (dev/examples/berlin-lake.json) as a still.
// Drawn covers are kept in memory and in localStorage under the day id and the time of its latest build, so a new
// build draws a new one; the last one per day shows at once while that is checked (lastCover). Photos are signed URLs (an hour on Supabase): those stay in memory only.
import { getBuild, getEpisode, getPhotos, steadyUrl, type Day } from './api.ts'
import lake from './dev/examples/berlin-lake.json'
import type { EpisodeFile, EpisodePlace } from './player/episode.ts'
import { renderCover } from './three/dayCover.ts'
import type { SceneLayout } from './three/sceneKit.ts'

export type Cover = {
  src: string
  kind: 'scene' | 'photo' | 'example'
  /** built days: how many places the episode has */
  places?: number
}

const PREFIX = 'rw-cover:v1:'
const mem = new Map<string, Cover>()

function stored(key: string): Cover | null {
  try {
    const s = localStorage.getItem(PREFIX + key)
    return s ? (JSON.parse(s) as Cover) : null
  } catch {
    return null
  }
}

/** Keeps a drawn cover; the day's covers of older builds go. Full storage: all other covers go, then one more try. */
function keep(key: string, dayId: string | null, cover: Cover): void {
  mem.set(key, cover)
  const drop = (keep: (k: string) => boolean) => {
    for (let i = localStorage.length - 1; i >= 0; i--) {
      const k = localStorage.key(i)
      if (k?.startsWith(PREFIX) && !keep(k)) localStorage.removeItem(k)
    }
  }
  try {
    if (dayId) drop((k) => !k.startsWith(`${PREFIX}${dayId}:`))
    localStorage.setItem(PREFIX + key, JSON.stringify(cover))
    if (dayId) localStorage.setItem(`${PREFIX}last:${dayId}`, key)
  } catch {
    try {
      drop(() => false)
      localStorage.setItem(PREFIX + key, JSON.stringify(cover))
    } catch {
      // storage blocked: memory only
    }
  }
}

/** The day's last drawn cover, before asking the API whether it is still current (each call takes a moment on
 *  Supabase): the cards show it at once, and coverFor() replaces it when the day was built again. */
export function lastCover(dayId: string): Cover | null {
  try {
    const key = localStorage.getItem(`${PREFIX}last:${dayId}`)
    return key ? (mem.get(key) ?? stored(key)) : null
  } catch {
    return null
  }
}

const minutes = (hhmm: string) => {
  const [h, m] = hhmm.split(':').map(Number)
  return (h || 0) * 60 + (m || 0)
}

/** The day's main place: the most photos, then the longest stay, then the earliest. */
export function mainPlace(places: EpisodePlace[]): EpisodePlace | null {
  let best: EpisodePlace | null = null
  for (const p of places) {
    if (!p.scene?.plinth) continue
    if (!best) best = p
    else if (p.photo_count !== best.photo_count) best = p.photo_count > best.photo_count ? p : best
    else if (minutes(p.to) - minutes(p.from) > minutes(best.to) - minutes(best.from)) best = p
  }
  return best
}

let example: Promise<Cover> | null = null

/** The lake example as a still, drawn once per browser. */
export function exampleCover(): Promise<Cover> {
  const had = mem.get('example') ?? stored('example')
  if (had) return Promise.resolve(had)
  example ??= renderCover(lake as unknown as SceneLayout).then((src) => {
    const c: Cover = { src, kind: 'example' }
    keep('example', null, c)
    return c
  })
  return example
}

/** The cover of a day (see the top of this file). Never throws: the example covers any failure. */
export async function coverFor(day: Day): Promise<Cover> {
  try {
    if (day.has_episode) {
      const build = await getBuild(day.id)
      const key = `${day.id}:${build?.updated_at ?? 'built'}`
      const had = mem.get(key) ?? stored(key)
      if (had) {
        mem.set(key, had)
        try {
          localStorage.setItem(`${PREFIX}last:${day.id}`, key)
        } catch {
          // memory only
        }
        return had
      }
      const ep = (await getEpisode(day.id)) as unknown as EpisodeFile
      const main = mainPlace(ep.places ?? [])
      if (main) {
        const cover: Cover = { src: await renderCover(main.scene), kind: 'scene', places: ep.places.length }
        keep(key, day.id, cover)
        return cover
      }
    }
    const key = `photo:${day.id}`
    const had = mem.get(key)
    if (had) return had
    const photos = await getPhotos(day.id)
    const first = photos
      .filter((p) => p.url)
      .sort((a, b) => (a.taken_at ?? '￿').localeCompare(b.taken_at ?? '￿'))[0]
    if (first) {
      const cover: Cover = { src: steadyUrl(first.id, first.url), kind: 'photo' }
      mem.set(key, cover)
      return cover
    }
  } catch {
    // the example below
  }
  return exampleCover()
}
