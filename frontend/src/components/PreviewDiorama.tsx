// The preview next to the forms: the lake of the Berlin test day (Jonas at the grill, Lea in her
// camping chair, Mia at the picnic table, Ben eating) as a live diorama to turn, move and zoom, in front of a soft
// sunset sky, the only sunset in the app. Used on the landing page, Create, Join and Build. Overlays (a narrator
// quote, a caption) go in as children; they let the pointer through (base.css, .preview-diorama), so a drag anywhere
// moves the scene.
//
// The time of day. As in the player, it shows only in the light (direction, colour, strength, shadows) and the sky
// colour, with no sun drawn; from dusk the night's lights come on (SceneView.setTimeOfDay). A clock like the player's
// shows the time.
// - Without `minutes` (Landing, Create, Join, Build before it starts): a calm loop through the day, morning, day,
//   golden hour, dusk, night, dawn, 24 hours in 14 s (LOOP_S). With reduced motion: a still afternoon.
// - With `minutes` (Build while it runs): that time, eased smoothly to each new value (at once with reduced motion);
//   always forwards, so leaving the loop for an earlier time runs on through the night to it.
import { useEffect, useRef, type ReactNode } from 'react'
import * as THREE from 'three'
import lake from '../dev/examples/berlin-lake.json'
import { fmt, reduceMotion } from '../player/util.ts'
import type { SceneLayout } from '../three/sceneKit.ts'
import { SceneView } from '../three/sceneView.ts'
import { dayLight, dayPart } from '../three/timeOfDay.ts'

/** Without its photo markers: an example, not someone's day. */
const EXAMPLE: SceneLayout = { ...(lake as unknown as SceneLayout), photos: [] }

const H = 60
/** The loop: 24 hours in LOOP_S seconds, at one even speed, night included. */
const LOOP_S = 14
const DAY = 24 * H
/** Where the loop starts on a fresh page: mid-morning. */
const LOOP_START = 9 * H
/** Reduced motion: one calm afternoon, no loop. */
const STILL = 16 * H
/** How long the time takes to catch up with a new value (the time constant of the easing). */
const EASE_S = 1.1

const wrap = (t: number) => ((t % 1440) + 1440) % 1440

/** The clock at a moment of the loop (the loop starts at 06:00). */
const cycleMinutes = (sec: number) => 6 * H + (sec / LOOP_S) * DAY

/** The moment of the loop that shows this time (to carry on from the time on screen). */
const cycleSecondsFor = (t: number) => (wrap(t - 6 * H) / DAY) * LOOP_S

/** The clock shows half hours only: minutes ticking by felt hectic. The light and sky stay smooth. */
const CLOCK_STEP = 30

type Props = { className?: string; hint?: boolean; minutes?: number; children?: ReactNode }

export default function PreviewDiorama({ className = '', hint = true, minutes, children }: Props) {
  const stage = useRef<HTMLDivElement>(null)
  const parts = useRef<Parts>({ clock: null, label: null, icon: null, moon: null })
  const view = useRef<SceneView | null>(null)
  const shown = useRef<number | null>(null)   // the time on screen

  // one view per mount, freed on unmount (StrictMode mounts twice). Light: pixel ratio at most 1.5, shadows drawn
  // once, paused while hidden or off screen (SceneView).
  useEffect(() => {
    const v = new SceneView(stage.current!, EXAMPLE, { lite: true, lateDay: true, pan: true })
    view.current = v
    // touches: a vertical swipe still scrolls the page (phones), a sideways drag turns, two fingers zoom and move
    const canvas = stage.current!.querySelector('canvas')
    if (canvas) canvas.style.touchAction = 'pan-y'
    if (shown.current !== null) paint(stage.current!, parts.current, v, shown.current)
    return () => {
      v.dispose()
      view.current = null
    }
  }, [])

  useEffect(() => {
    const el = stage.current!
    const show = (t: number) => {
      shown.current = t
      paint(el, parts.current, view.current, t)
    }
    const still = reduceMotion()
    let raf = 0
    let last = performance.now()
    const tick = (now: number) => {
      const dt = Math.min(1, (now - last) / 1000)   // at most 1 s: a hidden tab picks up where it was
      last = now
      return dt
    }

    // the loop, carrying on from the time on screen
    if (minutes === undefined) {
      if (still) return show(STILL)
      let sec = cycleSecondsFor(shown.current ?? LOOP_START)
      const step = (now: number) => {
        sec = (sec + tick(now)) % LOOP_S
        show(cycleMinutes(sec))
        raf = requestAnimationFrame(step)
      }
      show(cycleMinutes(sec))
      raf = requestAnimationFrame(step)
      return () => cancelAnimationFrame(raf)
    }

    // a set time: the first one at once, later ones eased forwards (each frame a share of the way that is left)
    if (shown.current === null || still) return show(minutes)
    let t = wrap(shown.current)
    if (t > minutes + 0.5) t -= 1440
    const step = (now: number) => {
      const dt = tick(now)
      t = Math.abs(minutes - t) < 0.5 ? minutes : t + (minutes - t) * (1 - Math.exp(-dt / EASE_S))
      show(t)
      if (t !== minutes) raf = requestAnimationFrame(step)
    }
    raf = requestAnimationFrame(step)
    return () => cancelAnimationFrame(raf)
  }, [minutes])

  return (
    <div className={`preview-diorama ${className}`} ref={stage}>
      {/* the clock, in the look of the player's (player.css .clock): sun or moon, time, part of the day */}
      <div className="diorama-clock" aria-hidden="true">
        <svg width="22" height="22" viewBox="0 0 26 26">
          <circle cx="13" cy="13" r="6" ref={(e) => { parts.current.icon = e }} />
          <circle cx="16" cy="11" r="5" fill="#ffffff" ref={(e) => { parts.current.moon = e }} />
        </svg>
        <span>
          <b ref={(e) => { parts.current.clock = e }} />
          <span ref={(e) => { parts.current.label = e }} />
        </span>
      </div>
      {hint && <p className="diorama-hint">Drag to turn · right-drag to move · scroll to zoom</p>}
      {children}
    </div>
  )
}

/* ------------------------------------------------------------------ the sky for a time of day */
// Blue overhead, a warm glow at the horizon that grows towards sunset; dusk and night in deeper blues (never purple).
// [share of the day (sunAt().p), colour overhead, colour at the horizon]
const SKY: [number, string, string][] = [
  [0, '#d3e3ef', '#f2e6dc'],
  [0.25, '#c9deef', '#eef0ee'],
  [0.5, '#bcd7ee', '#e6eff5'],
  [0.8, '#b9d0e6', '#f1dccb'],
  [0.92, '#b0c8e2', '#f2cbb0'],
  [1, '#a3bddb', '#efb995'],
]
const DUSK_TOP = new THREE.Color('#7f97bd')
const DUSK_HORIZON = new THREE.Color('#d6a690')
const NIGHT_TOP = new THREE.Color('#2c4266')
const NIGHT_HORIZON = new THREE.Color('#5a6f93')
const HAZE = new THREE.Color('#eef3f6')

/** Overhead, middle and horizon colours for the time t (minutes). */
function skyAt(t: number): [THREE.Color, THREE.Color, THREE.Color] {
  const s = dayLight(t)
  let i = 0
  while (i < SKY.length - 2 && s.p > SKY[i + 1][0]) i++
  const [p0, top0, hor0] = SKY[i]
  const [p1, top1, hor1] = SKY[i + 1]
  const f = Math.max(0, Math.min(1, (s.p - p0) / (p1 - p0)))
  const dusk = Math.min(1, s.after * 2), night = Math.max(0, s.after * 2 - 1)
  const top = new THREE.Color(top0).lerp(new THREE.Color(top1), f).lerp(DUSK_TOP, dusk).lerp(NIGHT_TOP, night)
  const horizon = new THREE.Color(hor0).lerp(new THREE.Color(hor1), f).lerp(DUSK_HORIZON, dusk).lerp(NIGHT_HORIZON, night)
  // the middle: the overhead blue paled towards a light haze by day (so blue never mixes with orange into mauve), a
  // little lighter than overhead by night
  const mid = top.clone().lerp(HAZE, 0.5 * (1 - s.after)).lerp(horizon, 0.3 * s.after)
  return [top, mid, horizon]
}

type Parts = { clock: HTMLElement | null; label: HTMLElement | null; icon: SVGCircleElement | null; moon: SVGCircleElement | null }

/** Light, sky and clock for the time t (minutes). Set on the elements directly: it runs every frame. */
function paint(el: HTMLElement, parts: Parts, view: SceneView | null, t: number) {
  view?.setTimeOfDay(t)
  const [top, mid, horizon] = skyAt(t)
  el.style.background = `linear-gradient(180deg, #${top.getHexString()} 0%, #${mid.getHexString()} 55%, #${horizon.getHexString()} 100%)`
  const s = dayLight(t)
  // the clock: the player HUD's time, label and icon colours (player/Hud.tsx SunIcon)
  const clock = Math.floor(wrap(t) / CLOCK_STEP) * CLOCK_STEP
  if (parts.clock) parts.clock.textContent = fmt(clock)
  if (parts.label) parts.label.textContent = dayPart(clock)
  parts.icon?.setAttribute('fill', s.after > 0.3 ? '#7f9cc0' : s.elev > 0.5 ? '#f3b48f' : '#e8875a')
  parts.moon?.setAttribute('display', s.after > 0.3 ? 'inline' : 'none')
}
