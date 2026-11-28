// The build's loading picture: a hand-drawn paper map over the 3D preview while the build runs. The
// route, stamps and photos follow the build's progress (0..1, the same value that moves the preview's light), no timer.
// Data: the day's photos (GET /photos, as the room shows them): their GPS and time give the places (photos taken near
// each other, in time order) and the thumbnails. Place names are only known after the build, so stamps say
// "Place 1", "Place 2" with the time of the first photo. A day without GPS gets sample positions.
import { useEffect, useMemo, useRef, useState } from 'react'
import { getPhotos, steadyUrl, type Photo } from '../api.ts'
import { reduceMotion } from '../player/util.ts'
import './TravelMap.css'

type Place = { n: string; t: string | null; x: number; y: number; thumbs: string[] }

const W = 800, H = 520
const MAX_PLACES = 6
const NEAR_M = 250
const cl = (x: number) => Math.max(0, Math.min(1, x))
/** HH:MM as written in the photo's own ISO time (its local clock). */
const clock = (iso: string | null) => (iso && /T\d\d:\d\d/.test(iso) ? iso.slice(11, 16) : null)

const SAMPLE: [number, number][] = [[470, 360], [560, 190], [190, 370]]

function metres(a: Photo, b: { lat: number; lng: number }) {
  const dy = (a.lat! - b.lat) * 111_000
  const dx = (a.lng! - b.lng) * 111_000 * Math.cos((b.lat * Math.PI) / 180)
  return Math.hypot(dx, dy)
}

/** Places from the photos: in time order, a photo more than NEAR_M from the current place's centre starts a new one.
 *  The biggest MAX_PLACES stay, back in time order, and are fitted (equirectangular) into the map box. */
function placesOf(photos: Photo[]): Place[] {
  const geo = photos.filter((p) => p.lat != null && p.lng != null).sort((a, b) => (a.taken_at ?? '').localeCompare(b.taken_at ?? ''))
  type Cluster = { lat: number; lng: number; photos: Photo[] }
  const cls: Cluster[] = []
  for (const p of geo) {
    const c = cls[cls.length - 1]
    if (c && metres(p, c) <= NEAR_M) {
      c.photos.push(p)
      c.lat += (p.lat! - c.lat) / c.photos.length
      c.lng += (p.lng! - c.lng) / c.photos.length
    } else cls.push({ lat: p.lat!, lng: p.lng!, photos: [p] })
  }
  const kept = cls.map((c, i) => ({ c, i })).sort((a, b) => b.c.photos.length - a.c.photos.length).slice(0, MAX_PLACES).sort((a, b) => a.i - b.i).map((k) => k.c)
  if (kept.length === 0) return []
  const k = Math.cos((kept[0].lat * Math.PI) / 180)
  const xs = kept.map((c) => c.lng * k), ys = kept.map((c) => -c.lat)
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)]
  const bx = [190, 610], by = [150, 400]   // the box the places fit in; room around it for stamps and photos
  const s = Math.min((bx[1] - bx[0]) / Math.max(x1 - x0, 1e-9), (by[1] - by[0]) / Math.max(y1 - y0, 1e-9))
  const ox = (bx[0] + bx[1]) / 2 - ((x0 + x1) / 2) * s, oy = (by[0] + by[1]) / 2 - ((y0 + y1) / 2) * s
  return kept.map((c, i) => ({
    n: `Place ${i + 1}`,
    t: clock(c.photos[0].taken_at),
    x: kept.length === 1 ? W / 2 : xs[i] * s + ox,
    y: kept.length === 1 ? H / 2 : ys[i] * s + oy,
    thumbs: c.photos.slice(0, 3).map((p) => steadyUrl(p.id, p.url)),
  }))
}

function sampleOf(photos: Photo[]): Place[] {
  const times = photos.map((p) => clock(p.taken_at)).filter((t): t is string => !!t).sort()
  return SAMPLE.map(([x, y], i) => ({ n: `Place ${i + 1}`, t: times.length ? times[Math.floor((i * (times.length - 1)) / 2)] : null, x, y, thumbs: [] }))
}

/** Where the stamp and the (up to 3) photos sit around a place, in map units: away from the other places (so they stay off
 *  the route and each other), clamped into the box. */
function layout(pl: Place, i: number, all: Place[]) {
  const cx = all.reduce((s, q) => s + q.x, 0) / all.length, cy = all.reduce((s, q) => s + q.y, 0) / all.length
  let dx = pl.x - cx, dy = pl.y - cy
  const len = Math.hypot(dx, dy)
  if (len < 20) { dx = 0; dy = -1 } else { dx /= len; dy /= len }
  const px = -dy, py = dx
  const at = (a: number, b: number) => ({ x: Math.max(60, Math.min(W - 60, pl.x + dx * a + px * b)), y: Math.max(50, Math.min(H - 50, pl.y + dy * a + py * b)) })
  return { stamp: at(95, 0), rot: [-8, 6, -5][i % 3], thumbs: [[at(50, 105), -5], [at(50, -105), 4], [at(170, 55), -3]] as const }
}

/** A smooth route through the places, one piece per hop. */
function hops(ps: Place[]): string[] {
  return ps.slice(1).map((b, i) => {
    const a = ps[i]
    const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2
    const dx = b.x - a.x, dy = b.y - a.y
    const bend = i % 2 ? -0.18 : 0.18
    return `M${a.x} ${a.y} Q${mx - dy * bend} ${my + dx * bend} ${b.x} ${b.y}`
  })
}

export default function TravelMap({ dayId, progress, show }: { dayId: string; progress: number; show: boolean }) {
  const [photos, setPhotos] = useState<Photo[] | null>(null)
  useEffect(() => {
    if (!show || photos) return
    getPhotos(dayId).then(setPhotos).catch(() => setPhotos([]))
  }, [dayId, show, photos])

  const real = useMemo(() => placesOf(photos ?? []), [photos])
  const sample = real.length === 0
  const places = useMemo(() => (sample ? sampleOf(photos ?? []) : real), [sample, real, photos])
  const n = places.length
  const t0 = (i: number) => 0.08 + (i * 0.8) / n
  const paths = useMemo(() => hops(places), [places])

  // the shown progress eases to the build's (it moves in steps); at once with reduced motion
  const [p, setP] = useState(progress)
  const target = useRef(progress)
  const still = reduceMotion()
  useEffect(() => {
    target.current = progress
    if (still) { setP(progress); return }
    let raf = 0, last = performance.now()
    const tick = (now: number) => {
      const dt = Math.min(0.1, (now - last) / 1000)
      last = now
      setP((cur) => (Math.abs(target.current - cur) < 0.0005 ? target.current : cur + (target.current - cur) * Math.min(1, dt * 1.5)))
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [progress, still])

  const pop = (u: number) => (u <= 0 ? 0 : still ? 1 : u >= 1 ? 1 : u < 0.5 ? 1.8 - 1.0 * (u / 0.5) : 0.8 + 0.2 * ((u - 0.5) / 0.5))
  const pct = (v: number, of: number) => `${(v / of) * 100}%`
  const finalU = cl((p - 0.97) / 0.03)
  const waiting = photos === null || p < t0(0)

  return (
    <div className={`travelmap${show ? ' on' : ''}`} aria-hidden={!show} role="img" aria-label="A hand-drawn map of your day, filling in as the build goes on">
      <div className="tm-board">
        <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden="true">
          <path d="M0 150 C90 120 140 190 230 170 S330 230 420 250 S560 300 640 280 S760 330 800 360" fill="none" stroke="#7fb0d6" strokeWidth="16" strokeLinecap="round" opacity=".8" />
          <path d="M0 150 C90 120 140 190 230 170 S330 230 420 250 S560 300 640 280 S760 330 800 360" fill="none" stroke="#f1e6cc" strokeWidth="4" strokeDasharray="2 14" opacity=".7" />
          <path d="M70 360 C60 320 110 300 160 315 C215 330 235 380 200 415 C160 445 90 430 70 360Z" fill="#9cc4e2" stroke="var(--accent)" strokeWidth="2" opacity=".9" />
          <path d="M90 365 q30 -12 60 0 M105 385 q25 -10 55 0" stroke="#fff" strokeWidth="2" fill="none" opacity=".7" />
          {paths.map((d, i) => {
            const u = cl((p - t0(i) - 0.02) / (0.8 / n - 0.04))
            return <path key={i} d={d} pathLength={1} fill="none" stroke="var(--orange)" strokeWidth="4" strokeLinecap="round"
              strokeDasharray={u >= 1 ? '0.025 0.02' : `${u} 1`} opacity={u > 0 ? 1 : 0} />
          })}
          <g fill="var(--orange)">{places.map((pl, i) => <circle key={i} cx={pl.x} cy={pl.y} r="6" opacity={p >= t0(i) ? 1 : 0.35} />)}</g>
        </svg>
        {places.map((pl, i) => {
          const lo = layout(pl, i, places)
          const u = cl((p - t0(i)) / 0.04)
          return (
            <div key={i}>
              <div className={`tm-stamp${i % 2 ? ' blue' : ''}`} style={{ left: pct(lo.stamp.x, W), top: pct(lo.stamp.y, H), opacity: u > 0 ? Math.min(1, u * 6) * 0.92 : 0, transform: `translate(-50%,-50%) rotate(${lo.rot}deg) scale(${pop(u)})` }}>
                <div><span>{pl.n}</span>{pl.t && <small>{pl.t}</small>}</div>
              </div>
              {pl.thumbs.map((src, j) => {
                const tu = cl((p - t0(i) - 0.03 - j * 0.02) / 0.03)
                const [at, r] = lo.thumbs[j]
                const sc = still ? (tu > 0 ? 1 : 0) : tu <= 0 ? 0.2 : 1 + Math.sin(tu * Math.PI) * 0.18
                return (
                  <div key={j} className="tm-thumb" style={{ left: pct(at.x, W), top: pct(at.y, H), opacity: tu > 0 ? 1 : 0, transform: `translate(-50%,-50%) rotate(${r}deg) scale(${sc})` }}>
                    <img src={src} alt="" loading="lazy" />
                  </div>
                )
              })}
            </div>
          )
        })}
        <div className="tm-stamp final blue" style={{ left: '50%', top: pct(470, H), opacity: finalU > 0 ? Math.min(1, finalU * 6) * 0.92 : 0, transform: `translate(-50%,-50%) rotate(-4deg) scale(${pop(finalU)})` }}>
          <div><span>Day complete</span></div>
        </div>
      </div>
      <p className="tm-note" style={{ opacity: waiting ? 1 : 0 }}>Finding your places…</p>
    </div>
  )
}
