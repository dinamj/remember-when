// The episode file and the player's data adapter.
//
// The episode is what pipeline/export.py writes as <day>/out/episode-<genre>.json.
// The API serves the day's episode (one genre per day) as GET /api/days/:dayId/episode, with photos
// as URLs instead of embedded data. adaptEpisode()
// turns the episode into the player's own data (people, places with scenes and poles, the trips, the day's span).
//
// Dev: with ?fixture=1 in the page URL the player reads public/dev-fixtures/episodes.json instead (all genres of the
// Berlin test day, with data-URL thumbnails; &genre= picks one, nature by default). Photos may come either way: a URL
// (`url`, or `file` as an absolute path or relative to the day's files) or a data URL (`thumb`).
import { ApiError, getDay, getDayMap, getEpisode } from '../api.ts';
import type { SceneLayout, Vec2, Venue } from '../three/sceneKit.ts';
import { MASTER_PALETTE } from '../three/palette.ts';
import { clamp, fmt, T } from './util.ts';
import type { Clip } from './voice.ts';

/* ================================================================ the episode file */
/** A narrator line and how long the player stays on it: the length of its voice clip when it has one (audio: the
 *  clip's day-relative path; audio_url: where the API serves it), else an estimate from its word count. */
export interface Line { text: string; seconds: number; audio?: string; audio_url?: string }

export interface EpisodeDay {
  title: string;
  /** YYYY-MM-DD */
  date: string;
  genre: string;
  genre_name: string;
  /** "HH:MM" */
  from: string;
  to: string;
  narration_seconds: number;
}

export interface EpisodePerson {
  id: string;
  name: string;
  pronouns?: string | null;
  color: string;
  color_name?: string;
  /** text colour on `color` */
  ink: string;
  photos_taken: number;
  in_photos?: number;
  first_seen: string | null;
  last_seen: string | null;
}

export interface EpisodeStop extends Line {
  photo: string;
  gag?: string | null;
}

export interface EpisodePole {
  /** nudged off the figures */
  at: Vec2;
  /** where the photos were taken */
  taken_at?: Vec2;
  photos: string[];
  /** who took most of them */
  by: string;
}

export interface EpisodePlace {
  id: string;
  site: string;
  name: string | null;
  label: string | null;
  /** short display name (export.short_name); older episode files lack it, then shortName() makes it */
  short_name?: string | null;
  area: string | null;
  street?: string | null;
  lat: number;
  lng: number;
  from: string;
  to: string;
  photo_count: number;
  chapter: { title: string; intro: Line; stops: EpisodeStop[] };
  poles: EpisodePole[];
  scene: SceneLayout;
}

export interface EpisodeTravel {
  from: string;
  to: string;
  how: 'streets' | 'straight';
  m: number;
  depart: string;
  arrive: string;
  /** [lat, lng] */
  pts: [number, number][];
  /** the narrator's line for the trip (the build's trips step; older episodes have none) */
  line?: Line;
  /** how long the map's trip takes in ms, instead of the length from its distance (rules.ts tripMs); set by hand (the
   *  demo day), the build doesn't write it */
  ms?: number;
}

export interface EpisodePhoto {
  id: string;
  /** path in the day folder (photos/<person>/<file>), or a URL from the API */
  file: string;
  /** the photo's URL, when the API gives one */
  url?: string;
  /** a small version: a data URL (dev fixture) or a URL */
  thumb?: string;
  by: string;
  time: string;
  place: string | null;
  on_the_way: [string, string] | null;
  people: string[];
  caption?: string;
  blurry?: boolean;
  burst?: string | null;
  burst_best?: boolean | null;
  camera_at: Vec2 | null;
  zone: string | null;
  /** [lat, lng], only on photos taken on the way (they have no scene, so the player shows them on the map) */
  gps?: [number, number] | null;
}

export interface EpisodeAward {
  id: string;
  name: string;
  winner: string;
  facts?: string;
  photo: string | null;
  tease: Line;
  why: string;
  line: Line;
  /** the Running Gag Star */
  bonus?: boolean;
  /** the winner's name, called out ("Ben!"; written into the episode, so it's voiced) */
  reveal?: Line;
}

/** The ceremony in the episode file: the awards in the order code chose, and the star of the day (the one person with
 *  two awards). Older files have a podium instead of star; the player still plays them. */
export interface EpisodeAwards {
  intro: Line;
  items: EpisodeAward[];
  star?: string | null;
  /** old files only: the ranking; its first place is taken as the star */
  podium?: { person: string; rank: number; stars: number; line: Line }[];
  outro: Line;
  /** "And the star of the day is…" and the star's name, called out (written into the episode, so they're voiced) */
  star_intro?: Line;
  star_reveal?: Line;
}

export interface EpisodeFile {
  version: number;
  day: EpisodeDay;
  /** source: "audio" (every line has a clip), "mixed" or "estimate" */
  timing?: { source: string; words_per_second: number; pad: number; min_seconds: number; voice?: string };
  people: EpisodePerson[];
  places: EpisodePlace[];
  travels: EpisodeTravel[];
  photos: EpisodePhoto[];
  cold_open: Line;
  closing: Line;
  running_gags?: unknown[];
  awards?: EpisodeAwards | null;
}

/* ================================================================ the map of the day */
/** The day's map from OpenStreetMap: GET /api/days/:dayId/map (backend/services/basemap.py, made by the build), or in
 *  dev mode (?fixture=1) the hand-made Berlin map, public/berlin-map.json. Metres from `origin` ([lng, lat]): x east,
 *  z south. */
export interface DayMap {
  origin: [number, number];
  /** [x0, z0, x1, z1] */
  bb: [number, number, number, number];
  /** polygons: rings of flat [x, z, x, z, ...] (wood, park, water, grass, built, cemetery) */
  areas: Record<string, number[][][]>;
  /** lines of flat [x, z, ...]: roads by class (motorway ... tertiary), rail, transit (suburban and subway lines above
   *  ground; `sbahn` in the Berlin fixture) */
  lines: Record<string, number[][]>;
  /** per place (the episode's place ids; 'code' and 'lake' in the Berlin fixture): small streets, paths, and buildings
   *  ([height, x, z, x, z, ...]) */
  detail: Record<string, { path?: number[][]; minor?: number[][]; bld?: number[][] }>;
  stations: Record<string, [number, number]>;
  /** where the places of `detail` are */
  places: Record<string, [number, number]>;
  /** flat [x, z, ...] */
  trees: number[];
  /** the outer ring: a larger, coarser map around the area (water, forests, parks, major roads) covering all the
   *  camera sees; fade: its edge's fade band (m), core_fade: the area's own edge fades into it over this band (m).
   *  Missing in older maps, the fixture and plain ground. */
  outer?: { bb: [number, number, number, number]; fade: number; core_fade: number; areas: Record<string, number[][][]>; lines: Record<string, number[][]> };
}

/** The day's map; null when the day has none (built before the map step, or OpenStreetMap was down): the player then
 *  shows plain ground (blankMap). */
export async function loadDayMap(dayId: string, fixture: boolean): Promise<DayMap | null> {
  if (!fixture) return getDayMap<DayMap>(dayId);
  const r = await fetch('/berlin-map.json');
  if (!r.ok) throw new Error('Could not load the map (' + r.status + ')');
  return (await r.json()) as DayMap;
}

/** Plain ground around the episode's places and routes, for a day without a map. */
export function blankMap(ep: EpisodeFile): DayMap {
  const pts: [number, number][] = [...ep.places.map((p) => [p.lat, p.lng] as [number, number]), ...(ep.travels || []).flatMap((t) => t.pts)];
  const lats = pts.map((p) => p[0]), lngs = pts.map((p) => p[1]);
  const origin: [number, number] = [(Math.min(...lngs) + Math.max(...lngs)) / 2, (Math.min(...lats) + Math.max(...lats)) / 2];
  const toMap = toMapOf({ origin }), xs = pts.map((p) => toMap(p[0], p[1]).x * U), zs = pts.map((p) => toMap(p[0], p[1]).z * U);
  const mx = Math.max(1500, (Math.max(...xs) - Math.min(...xs)) * 0.15), mz = Math.max(1500, (Math.max(...zs) - Math.min(...zs)) * 0.15);
  return { origin, bb: [Math.min(...xs) - mx, Math.min(...zs) - mz, Math.max(...xs) + mx, Math.max(...zs) + mz], areas: {}, lines: {}, detail: {},
    stations: {}, places: {}, trees: [] };
}

/* ================================================================ loading */
export interface LoadedEpisode {
  ep: EpisodeFile;
  /** the day's name from the API (the episode's title otherwise) */
  dayName: string | null;
  /** prefix for photo files given relative to the day folder */
  fileBase: string | null;
  /** the selfies by person id (members only; signed URLs on Supabase), for the map avatars */
  selfies?: Record<string, string>;
}

/** The day's episode, in the day's genre. fixtureGenre: with the dev fixture only, which of its genres to play (the
 *  first when null or unknown); the app itself never picks a genre here. */
export async function loadEpisode(dayId: string, fixture: boolean, fixtureGenre: string | null = null): Promise<LoadedEpisode> {
  if (fixture) {
    const r = await fetch('/dev-fixtures/episodes.json');
    if (!r.ok) throw new Error('No dev fixture (' + r.status + '). Generate frontend/public/dev-fixtures/episodes.json first.');
    const { episodes, thumbs } = (await r.json()) as { episodes: Record<string, EpisodeFile>; thumbs?: Record<string, string> };
    const ep = episodes[fixtureGenre && episodes[fixtureGenre] ? fixtureGenre : Object.keys(episodes)[0]];
    ep.photos.forEach((p) => { p.thumb = p.thumb || (thumbs || {})[p.id]; });
    // the test day's selfies, copied next to the fixture by scripts/player-data.mjs (a missing one keeps the letter)
    const selfies = Object.fromEntries(ep.people.map((p) => [p.id, '/dev-fixtures/selfies/' + p.id + '.jpg']));
    return { ep, dayName: null, fileBase: null, selfies };
  }
  const day = await getDay(dayId);   // an ApiError 404 here: no such day, or not one of the caller's (Supabase)
  const selfies = Object.fromEntries(day.people.filter((p) => p.selfie_url).map((p) => [p.id, p.selfie_url!]));
  return { ep: await episodeFile(dayId), dayName: day.name, fileBase: '/api/days/' + encodeURIComponent(dayId) + '/files/', selfies };
}

/** The episode from the API; its errors as plain Errors, so a 404 (not built yet) isn't taken for a missing day. */
async function episodeFile(dayId: string): Promise<EpisodeFile> {
  try {
    return (await getEpisode(dayId)) as unknown as EpisodeFile;
  } catch (err) {
    throw new Error(err instanceof ApiError ? err.message : 'Could not load the episode.');
  }
}

/** Supabase backend: the photos' signed URLs run out after an hour. Fetches the episode again and puts the new URLs
 *  into the model in place (the photos on the poles, on the way and in the ceremony), so whatever loads from now on
 *  gets a fresh one; what has loaded already stays as it is. */
export async function refreshPhotoUrls(M: EpisodeModel, dayId: string): Promise<void> {
  const fresh = Object.fromEntries((await episodeFile(dayId)).photos.map((p) => [p.id, p]));
  const swapped = new Map<string, string>();
  for (const ph of [...M.allPhotos, ...M.wayPhotos]) {
    const p = fresh[ph.id];
    if (!p) continue;
    const url = photoUrlOf(p, null), thumb = thumbOf(p, url);
    if (!url) continue;
    swapped.set(ph.url, url);
    ph.url = url;
    ph.thumb = thumb;
  }
  M.ceremony.forEach((c) => { c.photo = swapped.get(c.photo) ?? c.photo; });
}

/* ================================================================ the adapter */
export interface PPerson {
  id: string;
  name: string;
  color: string;
  ink: string;
  shirt: string;
  pants: string;
  /** the clothes as palette colour names, for the kit's figures (the award ceremony) */
  shirtName?: string;
  legsName?: string;
  /** minutes of the day the person is on the map */
  from: number;
  to: number;
  photos: number;
  /** their selfie, when they gave one (the picture in their map avatar) */
  selfie?: string;
}

export interface PPhoto {
  id: string;
  /** "HH:MM" */
  t: string;
  /** minutes of the day */
  time: number;
  by: string;
  /** where the photo was taken from, and what it looks at (scene metres, y up) */
  cam: [number, number, number];
  look: [number, number, number];
  people: string[];
  line: string;
  seconds: number;
  /** what the photo shows (the per-photo call), shown for photos on the way, which have no narrator line */
  caption?: string;
  /** a photo taken on the way: where it was taken on the map (map units), how far along its route the group passes
   *  it (0..1, the route point nearest to it) and when (minutes of the day, by that fraction) */
  way?: { x: number; z: number; f: number; t: number };
  /** the photo, for the panel */
  url: string;
  /** a small version, for the poles and the panel's thumbnails */
  thumb: string;
  pole: PPole;
  /** index on its pole */
  k: number;
}

export interface PPole {
  at: Vec2;
  by: string;
  title: string;
  photos: PPhoto[];
  index: number;
  place: PPlace;
  /** the photos taken on the way of this trip (index into travels), shown on the map instead of on a pole */
  travel?: number;
}

export interface PPlace {
  id: string;
  /** the short name (map labels, place card, timeline, "On the way to …") */
  name: string;
  /** the narrator's longer label, capitalised ("The World Trade Center plaza in Manhattan"); the name if there's none */
  label: string;
  sub: string;
  from: number;
  to: number;
  count: number;
  color: string;
  /** map units (50 m), x east, z south */
  map: { x: number; z: number };
  layout: SceneLayout;
  outdoor: boolean;
  intro: Line;
  title: string;
  poles: PPole[];
}

/** One route between two places. pts: metres, flat [x, z, ...]. */
export interface RouteLeg {
  mode: 'route';
  pts: number[];
  label: string;
  m: number;
  min: number;
  /** the trip's length on the map in ms when the episode sets it (EpisodeTravel.ms) */
  ms?: number;
}

export interface Travel {
  from: number;
  to: number;
  a: PPlace;
  b: PPlace;
  legs: [number, number];
  /** the photos taken on the way, in the order the route passes them, as one pole for the photo panel (null: none) */
  way: PPole | null;
}

/** One award of the ceremony. */
export interface CerAward {
  /** the card's title: the award's name, "Bonus: …" for the running gag */
  kind: string;
  who: string;
  why: string;
  tease: string;
  /** the winner's name, called out: "Ben!" */
  reveal: string;
  line: string;
  /** the proof photo's URL */
  photo: string;
}

/** The end of the ceremony: the star of the day (the only one with two awards). */
export interface CerStar {
  who: string;
  /** the names of their awards */
  awards: string[];
  /** "And the star of the day is…", then their name called out */
  intro: string;
  reveal: string;
}

export interface EpisodeModel {
  ep: EpisodeFile;
  dayName: string;
  /** the city most places are in (the last part of their OSM area, "Neukölln, Berlin"), null when unknown */
  city: string | null;
  map: DayMap;
  people: PPerson[];
  P: Record<string, PPerson>;
  DAY: { start: number; end: number };
  places: PPlace[];
  routes: RouteLeg[];
  /** [depart, arrive] per route, minutes */
  legT: [number, number][];
  /** the narrator's line per route: the episode's trip line, else "10:42. On to …" (older episodes) */
  legLines: string[];
  travels: Travel[];
  allPhotos: PPhoto[];
  /** the photos taken on the way, all trips */
  wayPhotos: PPhoto[];
  photoCount: number;
  ceremony: CerAward[];
  /** null: no awards, or nobody to crown */
  star: CerStar | null;
  /** the narrator's lines that open and close the ceremony ('' when the episode has none) */
  cerIntro: string;
  cerOutro: string;
  /** the episode's narration, seconds (the share poster) */
  seconds: number;
  /** the narrator's voice clips, by line text (lines with an audio_url) */
  clips: Record<string, Clip>;
}

/** metres per scene unit on the map */
export const U = 50;
const PLACE_COLORS = ['#e8c9a8', '#c9a7e8', '#9dc4a0', '#a8c8e8', '#e8a8b8'];

const pal = (name: string | undefined): string | undefined => {
  const v = name ? (MASTER_PALETTE as Record<string, number>)[name] : undefined;
  return v != null ? '#' + v.toString(16).padStart(6, '0') : undefined;
};
const venueOf = (L: SceneLayout): Venue => (L.venue && typeof L.venue === 'object' ? L.venue : { kind: L.venue || 'venue', indoor: true });
/** width of the small photo copies (px): a pole's frame is about 1 m across */
const THUMB_W = 640;
const isUrl = (s: string) => /^(\/|https?:|data:|blob:)/.test(s);

/** map position: metres from the map's origin / U, x east, z south */
export function toMapOf(map: Pick<DayMap, 'origin'>) {
  return (lat: number, lng: number) => ({ x: (lng - map.origin[0]) * 111320 * Math.cos(map.origin[1] * Math.PI / 180) / U, z: -(lat - map.origin[1]) * 111320 / U });
}

const SHORT_MAX = 24;
const SHORT_TAIL = new Set(['of', 'the', 'a', 'an', 'and', 'at', 'in', 'on', 'by', 'near', 'to']);

/** A place's short display name, for episode files written before export.py had short_name. The same rule as
 *  export.short_name: a short OSM name, or the label without a leading "the", cut before " in ", " on ", " at ",
 *  " near ", " by ", ", " or " - "; the cut label when it starts with the OSM name and says more ("Gorilla Bäckerei"). */
export function shortName(name: string | null | undefined, label: string | null | undefined): string {
  let lab = (label || '').trim();
  if (!(name && name.startsWith('The ') && lab.startsWith('The '))) lab = lab.replace(/^[Tt]he /, '');
  lab = lab.split(/ (?:in|on|at|near|by) |, | - /)[0].trim();
  lab = lab.slice(0, 1).toUpperCase() + lab.slice(1);
  if (name && name.length <= SHORT_MAX) return lab.toLowerCase().startsWith(name.toLowerCase()) && lab.length <= SHORT_MAX ? lab : name;
  let s = lab || (name || '').trim();
  if (s.length > SHORT_MAX) {
    const words = s.slice(0, SHORT_MAX + 1).split(' ');
    s = words.length > 1 ? words.slice(0, -1).join(' ') : s.slice(0, SHORT_MAX);
    while (s.includes(' ') && SHORT_TAIL.has(s.slice(s.lastIndexOf(' ') + 1).toLowerCase())) s = s.slice(0, s.lastIndexOf(' '));
  }
  return s;
}

const photoUrlOf = (p: EpisodePhoto, fileBase: string | null) => p.url || (p.file && isUrl(p.file) ? p.file : p.file && fileBase ? fileBase + p.file : '') || p.thumb || '';
// the poles, the photo pins and the panel's strip take a small copy: the API makes one of a day's file (?w=), or gives
// a signed `thumb` (Supabase)
const thumbOf = (p: EpisodePhoto, url: string) => p.thumb || (/^\/api\/days\/[^/]+\/files\//.test(url) && !url.includes('?') ? url + '?w=' + THUMB_W : url);

export function adaptEpisode(loaded: LoadedEpisode, map: DayMap): EpisodeModel {
  const { ep, fileBase } = loaded;
  const photoUrl = (p: EpisodePhoto) => photoUrlOf(p, fileBase);

  // people: colour from the people palette (picked in the profile), clothes from the photos
  const shirtOf: Record<string, string | undefined> = {}, legsOf: Record<string, string | undefined> = {};
  const shirtName: Record<string, string | undefined> = {}, legsName: Record<string, string | undefined> = {};
  ep.places.forEach((pl) => (pl.scene.people || []).forEach((f) => { shirtOf[f.id] ??= pal(f.shirt); legsOf[f.id] ??= pal(f.legs); shirtName[f.id] ??= f.shirt; legsName[f.id] ??= f.legs; }));
  const people: PPerson[] = ep.people.map((p) => ({ id: p.id, name: p.name, color: p.color, ink: p.ink, shirt: shirtOf[p.id] || '#8a8f98', pants: legsOf[p.id] || '#4a5f82',
    shirtName: shirtName[p.id], legsName: legsName[p.id],
    from: p.first_seen ? T(p.first_seen) - 5 : 0, to: p.last_seen ? T(p.last_seen) + 20 : 0, photos: p.photos_taken,
    selfie: loaded.selfies?.[p.id] }));
  const P = Object.fromEntries(people.map((p) => [p.id, p]));
  const placeTimes = ep.places.flatMap((pl) => [T(pl.from), T(pl.to)]);
  const DAY = { start: Math.floor((Math.min(...placeTimes) - 30) / 120) * 120, end: Math.ceil((Math.max(...placeTimes) + 30) / 120) * 120 };

  const toMap = toMapOf(map);
  const PHOTO = Object.fromEntries(ep.photos.map((p) => [p.id, p]));
  const places: PPlace[] = ep.places.map((pl, i) => {
    const L = pl.scene, zoneOf = Object.fromEntries((L.zones || []).map((z) => [z.id, z]));
    const posOf = Object.fromEntries((L.people || []).map((f) => [f.id, f.at]));
    const stopLine = Object.fromEntries(pl.chapter.stops.map((s) => [s.photo, s]));
    const venue = venueOf(L);
    const place = {
      id: pl.id, name: pl.short_name || shortName(pl.name, pl.label), label: pl.label ? pl.label[0].toUpperCase() + pl.label.slice(1) : pl.name || pl.id, sub: [venue.kind, pl.area].filter(Boolean).join(' · '),
      from: T(pl.from), to: T(pl.to), count: pl.photo_count, color: PLACE_COLORS[i % PLACE_COLORS.length], map: toMap(pl.lat, pl.lng),
      layout: L, outdoor: !venue.indoor, intro: pl.chapter.intro, title: pl.chapter.title, poles: [] as PPole[],
    } satisfies PPlace;
    // only photos the episode still lists (the API drops those of someone removed from the day); a pole left empty goes
    const kept = pl.poles.map((po) => ({ ...po, photos: po.photos.filter((id) => PHOTO[id]) })).filter((po) => po.photos.length)
    place.poles = kept.map((po, index) => {
      const pole: PPole = { at: po.at, by: po.by, title: (zoneOf[PHOTO[po.photos[0]]?.zone ?? ''] || {}).label || 'Photos', photos: [], index, place };
      pole.photos = po.photos.map((id, k) => {
        const ph = PHOTO[id], st = stopLine[id], cam = ph.camera_at || po.at;
        const ats = ph.people.map((q) => posOf[q]).filter(Boolean);
        const look: Vec2 = ats.length ? [ats.reduce((a, b) => a + b[0], 0) / ats.length, ats.reduce((a, b) => a + b[1], 0) / ats.length]
          : ((ph.zone && zoneOf[ph.zone]) || { at: [0, 0] as Vec2 }).at;
        const url = photoUrl(ph);
        return { id, t: ph.time, time: T(ph.time), by: ph.by, cam: [cam[0], 1.6, cam[1]], look: [look[0], 0.9, look[1]], people: ph.people,
          line: st ? st.text : '', seconds: st ? st.seconds : 0, url, thumb: thumbOf(ph, url), pole, k };
      });
      return pole;
    });
    return place;
  });

  // the trip: one route per gap between places (pipeline/route.py), along the streets and spanning the whole gap. We
  // don't know how the group travelled, so it's shown as a neutral route, not as a walk or a ride.
  const metresOf = (ll: [number, number]) => { const m = toMap(ll[0], ll[1]); return [m.x * U, m.z * U]; };
  const placeById = Object.fromEntries(places.map((p) => [p.id, p]));
  const travels: Travel[] = [], routes: RouteLeg[] = [], legT: [number, number][] = [], legLines: string[] = [];
  (ep.travels || []).forEach((tr, gi) => {
    const a = placeById[tr.from], b = placeById[tr.to], to = b.name.replace(/^The /, 'the ');
    const pts = tr.pts.flatMap(metresOf), t0 = T(tr.depart), t1 = T(tr.arrive);
    routes.push({ mode: 'route', pts, label: 'On the way to ' + to, m: tr.m, min: Math.round(t1 - t0), ms: tr.ms });
    legT.push([t0, t1]);
    legLines.push(tr.line?.text || fmt(t0) + '. On to ' + b.label.replace(/^The /, 'the ') + '.');   // older episodes: the long label
    // photos taken on the way (the pipeline's on_the_way, with their GPS): passed where the route comes nearest to them
    const onWay = ep.photos.filter((p) => p.gps && p.on_the_way && p.on_the_way[0] === tr.from && p.on_the_way[1] === tr.to)
      .map((p) => { const [x, z] = metresOf(p.gps!), f = nearestOnRoute(pts, x, z); return { p, x, z, f }; })
      .sort((u, v) => u.f - v.f || T(u.p.time) - T(v.p.time));
    let way: PPole | null = null;
    if (onWay.length) {
      const votes: Record<string, number> = {}; onWay.forEach((w) => { votes[w.p.by] = (votes[w.p.by] || 0) + 1; });
      way = { at: [0, 0], by: Object.keys(votes).sort((u, v) => votes[v] - votes[u])[0], title: 'On the way to ' + to, photos: [], index: 0, place: a, travel: gi };
      const pole = way;
      pole.photos = onWay.map(({ p, x, z, f }, k) => {
        const url = photoUrl(p);
        return { id: p.id, t: p.time, time: T(p.time), by: p.by, cam: [0, 0, 0], look: [0, 0, 0], people: p.people, line: '', seconds: 0, caption: p.caption || '',
          way: { x: x / U, z: z / U, f, t: t0 + f * (t1 - t0) }, url, thumb: thumbOf(p, url), pole, k } satisfies PPhoto;
      });
    }
    travels.push({ from: a.to, to: b.from, a, b, legs: [routes.length - 1, routes.length - 1], way });
  });
  const allPhotos = places.flatMap((pl) => pl.poles.flatMap((po) => po.photos));
  const wayPhotos = travels.flatMap((g) => g.way?.photos ?? []);

  // the award ceremony: awards in the episode's order, then the star of the day
  const urlOf = (id: string) => allPhotos.find((x) => x.id === id)?.url || (PHOTO[id] ? photoUrl(PHOTO[id]) : '');
  const aw = ep.awards;
  const ceremony: CerAward[] = (aw ? aw.items : []).map((a) => ({ kind: a.bonus || a.id === 'gag' ? 'Bonus: ' + a.name : a.name, who: a.winner, why: a.why,
    tease: a.tease.text, reveal: a.reveal?.text || (P[a.winner]?.name ?? a.winner) + '!', line: a.line.text, photo: a.photo ? urlOf(a.photo) : '' }));
  const starId = aw ? (aw.star !== undefined ? aw.star : starOf(aw)) : null;
  const star: CerStar | null = aw && starId && P[starId] ? { who: starId, awards: aw.items.filter((a) => a.winner === starId).map((a) => a.name),
    intro: aw.star_intro?.text || 'And the star of the day is…', reveal: aw.star_reveal?.text || P[starId].name + '!' } : null;

  const cities = ep.places.map((pl) => (pl.area || '').split(',').pop()!.trim()).filter(Boolean);
  const city = cities.sort((a, b) => cities.filter((c) => c === b).length - cities.filter((c) => c === a).length)[0] ?? null;

  // the narrator's clips (the build's voice step), by line text
  const lines: (Line | undefined)[] = [ep.cold_open, ep.closing, ...ep.places.flatMap((pl) => [pl.chapter.intro, ...pl.chapter.stops]),
    ...(ep.travels || []).map((tr) => tr.line), aw?.intro, aw?.outro, aw?.star_intro, aw?.star_reveal,
    ...(aw ? aw.items.flatMap((a) => [a.tease, a.reveal, a.line]) : [])];
  const clips: Record<string, Clip> = {};
  lines.forEach((x) => { if (x?.audio_url && x.text) clips[x.text] = { url: x.audio_url, seconds: x.seconds }; });

  return { ep, dayName: loaded.dayName || ep.day.title, city, map, people, P, DAY, places, routes, legT, legLines, travels, allPhotos,
    wayPhotos, photoCount: ep.photos.length, ceremony, star, cerIntro: aw?.intro?.text ?? '', cerOutro: aw?.outro?.text ?? '', seconds: ep.day.narration_seconds ?? 0,
    clips };
}

/** The star of the day in an older episode file (a podium, no star): its first place, else whoever
 *  has the most awards, if only one person does. */
export function starOf(aw: EpisodeAwards): string | null {
  const first = aw.podium?.find((r) => r.rank === 1);
  if (first) return first.person;
  const n: Record<string, number> = {};
  aw.items.forEach((a) => { n[a.winner] = (n[a.winner] || 0) + 1; });
  const top = Object.entries(n).sort((a, b) => b[1] - a[1]);
  return top.length && (top.length === 1 || top[0][1] > top[1][1]) ? top[0][0] : null;
}

/* ================================================================ derived, pure */
/** How far along a route (flat [x, z, ...], metres) its point nearest to (x, z) is: 0 at the start, 1 at the end. */
export function nearestOnRoute(pts: number[], x: number, z: number): number {
  let best = Infinity, at = 0, run = 0;
  for (let k = 2; k < pts.length; k += 2) {
    const ax = pts[k - 2], az = pts[k - 1], dx = pts[k] - ax, dz = pts[k + 1] - az, len = Math.hypot(dx, dz);
    const s = len ? clamp(((x - ax) * dx + (z - az) * dz) / (len * len), 0, 1) : 0;
    const d = Math.hypot(ax + dx * s - x, az + dz * s - z);
    if (d < best) { best = d; at = run + s * len; }
    run += len;
  }
  return run ? at / run : 0;
}

export function placeAt(M: EpisodeModel, t: number): PPlace | null {
  return M.places.find((pl) => t >= pl.from && t <= pl.to) || null;
}

export function isTravelling(M: EpisodeModel, t: number): boolean {
  return M.travels.some((g) => t > g.from && t < g.to);
}

/** Which route the group is on at t: -1 before the first,
 *  routes.length after the last; wait: before the route starts; f: how far along. */
export function legAt(M: EpisodeModel, t: number): { leg: number; wait?: boolean; f?: number } {
  const { legT } = M;
  if (!legT.length || t <= legT[0][0]) return { leg: -1 };
  for (let i = 0; i < legT.length; i++) {
    const [a, b] = legT[i];
    if (t < a) return { leg: i, wait: true };
    if (t <= b) return { leg: i, f: (t - a) / (b - a) };
  }
  return { leg: legT.length };
}

/** Where a person is at t: at a place, travelling, or not in the day (yet). */
export function personWhere(M: EpisodeModel, p: PPerson, t: number): { place?: PPlace; travel?: boolean } | null {
  if (t < p.from || t > p.to) return null;
  for (const pl of M.places) if (t >= pl.from - 10 && t <= pl.to) return { place: pl };
  if (isTravelling(M, t)) return { travel: true };
  return null;
}

/** The "how they got there" chip on the map while the group travels; null: hidden. */
export function modeChipAt(M: EpisodeModel, t: number, active: string): { title: string; sub: string } | null {
  if (!isTravelling(M, t) || active !== 'map') return null;
  const r = legAt(M, t);
  if (r.leg < 0 || r.leg >= M.routes.length) return null;
  const L = M.routes[r.leg];
  return { title: L.label, sub: (L.m / 1000).toFixed(1).replace('.0', '') + ' km' };
}
