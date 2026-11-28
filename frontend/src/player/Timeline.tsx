import { useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent } from 'react'
import type { PlayerController } from './controller.ts'
import type { EpisodeModel } from './episode.ts'
import { buildScale, edgeLabels } from './timelineScale.ts'
import { skyColor, sunAt } from './util.ts'

/** Text widths for the scale, measured in the page's own font (a guess before fonts load is fine: it's redone on resize). */
let measureCtx: CanvasRenderingContext2D | null = null
function textW(text: string, font: string): number {
  measureCtx = measureCtx || document.createElement('canvas').getContext('2d')
  if (!measureCtx) return text.length * 7
  measureCtx.font = font
  return measureCtx.measureText(text).width
}

const icon = (d: string) => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={d} /></svg>
)

type Props = {
  M: EpisodeModel
  t: number
  playing: boolean
  voice: boolean
  ctl: PlayerController | null
  /** the stage is on the award ceremony: the playhead sits on the ceremony's block */
  ceremony: boolean
  /** the keyboard shortcuts work (not while the share screen is open) */
  keys: boolean
}

/** Keyboard shortcuts: the key "clicks" its button, so it does exactly what the button does, and the
 *  button gets the same press-in as a click. */
const KEYS: Record<string, number> = { ' ': 1, ArrowLeft: 0, ArrowRight: 2, m: 3, M: 3 }

const TROPHY = (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M7 4h10v5a5 5 0 0 1-10 0z" /><path d="M7 6H4.5a2.5 2.5 0 0 0 2.6 4.4M17 6h2.5a2.5 2.5 0 0 1-2.6 4.4" /><path d="M12 14v4M8 21h8M9.5 18h5" />
  </svg>
)

/** Controls (previous, play, next, sound) and the chapter bar with the sky of the day, photo dots and
 *  the playhead. Place-first, not linear in time: each
 *  place's block is wide enough for its name, with its arrival and departure times on its edges (timelineScale.ts). The photos taken on the way sit on their trip as dots in
 *  the photographer's colour, where the group passes them; clicking one opens it. After the day's end, set apart by a
 *  gap, the award ceremony's block: clicking it goes to the ceremony, and the playhead sits on it while it's on. */
export default function Timeline({ M, t, playing, voice, ctl, ceremony, keys }: Props) {
  const controlsRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!keys) return
    const typing = (el: EventTarget | null) => el instanceof HTMLElement && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName))
    const skip = (e: KeyboardEvent) => !(e.key in KEYS) || e.ctrlKey || e.metaKey || e.altKey || typing(e.target)
    const down = (e: KeyboardEvent) => {
      if (skip(e)) return
      e.preventDefault()   // no page scroll on Space or the arrows, no native click of a focused button
      if (e.repeat && (e.key === ' ' || e.key.toLowerCase() === 'm')) return
      const b = controlsRef.current?.children[KEYS[e.key]] as HTMLButtonElement | undefined
      if (!b) return
      b.click()
      b.classList.remove('pressed'); void b.offsetWidth; b.classList.add('pressed')
      window.setTimeout(() => b.classList.remove('pressed'), 160)
    }
    // a focused button would also click itself on Space's key-up
    const up = (e: KeyboardEvent) => { if (e.key === ' ' && !skip(e)) e.preventDefault() }
    document.addEventListener('keydown', down)
    document.addEventListener('keyup', up)
    return () => { document.removeEventListener('keydown', down); document.removeEventListener('keyup', up) }
  }, [keys])

  const dayRef = useRef<HTMLDivElement>(null)
  const chaptersRef = useRef<HTMLDivElement>(null)
  const drag = useRef(false)
  // the space the day has, px, and whether it's the phone layout (smaller minimums and text, as in player.css)
  const [avail, setAvail] = useState(0)
  const [phone, setPhone] = useState(() => window.matchMedia('(max-width: 640px)').matches)
  useLayoutEffect(() => {
    const el = dayRef.current; if (!el) return
    const mq = window.matchMedia('(max-width: 640px)')
    const ro = new ResizeObserver(() => { setAvail(el.clientWidth); setPhone(mq.matches) })
    ro.observe(el); setAvail(el.clientWidth)
    return () => ro.disconnect()
  }, [])
  // names are measured in the page's web fonts: measure again once they've loaded
  const [fonts, setFonts] = useState(0)
  useEffect(() => { let alive = true; void document.fonts?.ready.then(() => { if (alive) setFonts((n) => n + 1) }); return () => { alive = false } }, [])

  const S = useMemo(() => {
    const family = getComputedStyle(document.body).fontFamily, mono = getComputedStyle(document.documentElement).getPropertyValue('--mono') || 'monospace'
    const nameFont = `600 ${phone ? 11 : 12}px ${family}`, pad = (phone ? 12 : 20) + 4   // + a little slack: an exact fit still gets "…"
    const timeFont = `11px ${mono}`
    const scale = buildScale(M, Math.max(avail, 1), {
      placeMax: 160, tripMin: phone ? 8 : 12, edgeMin: phone ? 4 : 6,
      nameW: (n) => textW(n, nameFont) + pad, timeW: textW('00:00', timeFont),
    })
    return { scale, labels: edgeLabels(scale, (t) => textW(t, timeFont) + 2) }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- fonts: measure again when the web fonts are in
  }, [M, avail, phone, fonts])

  const fixed = useMemo(() => {
    const sc = S.scale, pc = (x: number) => (x / sc.width * 100) + '%'
    // the sky: the time of day's colour at each block's edges and middle, where that time sits on the scale
    const stops: string[] = []
    sc.segs.forEach((g) => [g.t0, (g.t0 + g.t1) / 2, g.t1].forEach((x) => { const s = sunAt(x); stops.push('#' + skyColor(s.p, s.after).getHexString() + ' ' + pc(sc.x(x))) }))
    const chaps = sc.segs.filter((g) => g.kind !== 'edge').map((g) => ({
      key: g.place ? g.place.id : 'travel' + g.t0, from: g.t0, to: g.t1, label: g.place?.name ?? '', color: g.place?.color as string | undefined,
      travel: g.kind === 'trip', left: pc(g.x0), width: pc(g.x1 - g.x0) }))
    const dots = M.allPhotos.map((ph) => ({ key: ph.id, left: pc(sc.x(ph.time)) }))
    const way = M.wayPhotos.map((ph) => ({ ph, left: pc(sc.x(ph.way!.t)), color: M.P[ph.by]?.color, label: 'Photo on the way by ' + (M.P[ph.by]?.name ?? ph.by) + ' · ' + ph.t }))
    const times = S.labels.map((l) => ({ text: l.text, left: pc(l.x) }))
    return { sky: 'linear-gradient(90deg,' + stops.join(',') + ')', chaps, dots, way, times }
  }, [M, S])

  const scrolls = S.scale.width > avail + 1
  const head = S.scale.x(t)
  // a timeline wider than the screen keeps the playhead in view
  useEffect(() => {
    const el = dayRef.current; if (!el || !scrolls || drag.current) return
    if (head < el.scrollLeft + 24 || head > el.scrollLeft + el.clientWidth - 24) el.scrollTo({ left: head - el.clientWidth / 2, behavior: 'smooth' })
  }, [head, scrolls])

  // drag anywhere on the bar to move through the day
  const toT = (e: PointerEvent) => { const r = chaptersRef.current!.getBoundingClientRect(); return S.scale.t((e.clientX - r.left) / r.width * S.scale.width) }
  const down = (e: PointerEvent<HTMLDivElement>) => { drag.current = true; e.currentTarget.setPointerCapture(e.pointerId); ctl?.scrubTo(toT(e), true) }
  const move = (e: PointerEvent<HTMLDivElement>) => { if (drag.current) ctl?.scrubTo(toT(e), false) }
  const up = () => { drag.current = false }

  return (
    <div className="card timeline">
      <div className="controls" ref={controlsRef}>
        <button className="ctl" type="button" aria-label={ceremony ? 'Previous award' : 'Previous place'} title={(ceremony ? 'Previous award' : 'Previous') + ' (←)'} aria-keyshortcuts="ArrowLeft" onClick={() => ctl?.prevChapter()}>{icon('M6 5v14M19 5l-9 7 9 7z')}</button>
        <button className="play" type="button" aria-label={(playing ? 'Pause ' : 'Play ') + (ceremony ? 'ceremony' : 'walkthrough')} title={(playing ? 'Pause' : 'Play') + ' (Space)'} aria-keyshortcuts="Space" onClick={() => ctl?.togglePlay()}>
          <svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true">
            {playing
              ? <><rect x="6" y="5" width="4" height="14" rx="1" fill="#fff" /><rect x="14" y="5" width="4" height="14" rx="1" fill="#fff" /></>
              : <path d="M8 5l12 7-12 7z" fill="#fff" />}
          </svg>
        </button>
        <button className="ctl" type="button" aria-label={ceremony ? 'Next award' : 'Next place'} title={(ceremony ? 'Next award' : 'Next') + ' (→)'} aria-keyshortcuts="ArrowRight" onClick={() => ctl?.nextChapter()}>{icon('M18 5v14M5 5l9 7-9 7z')}</button>
        <button className="ctl sound" type="button" aria-pressed={!voice} aria-label="Mute sound" title={(voice ? 'Mute' : 'Unmute') + ' (M)'} aria-keyshortcuts="M" onClick={() => ctl?.toggleVoice()}>
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M4 9v6h4l5 4V5L8 9z" />
            {voice ? <path d="M16 9a4 4 0 0 1 0 6M19 6a8 8 0 0 1 0 12" /> : <path d="M3 3l18 18" />}
          </svg>
        </button>
      </div>
      <div className="track">
        <div className={'day' + (scrolls ? ' scrolls' : '')} ref={dayRef}>
        <div className="dayin" style={scrolls ? { width: S.scale.width } : undefined} onPointerDown={down} onPointerMove={move} onPointerUp={up}>
          <div className="ticks">{fixed.times.map((d, i) => <span key={i} style={{ left: d.left }}>{d.text}</span>)}</div>
          <div className="chapters" ref={chaptersRef}>
            <div className="sky" style={{ background: fixed.sky }} />
            {fixed.chaps.map((c) => (
              <div key={c.key} className={'chap' + (c.travel ? ' travel' : '')} style={{ left: c.left, width: c.width, background: c.color }}
                aria-current={String(!ceremony && t >= c.from && t <= c.to) as 'true' | 'false'}>{c.label && <span>{c.label}</span>}</div>
            ))}
            {fixed.dots.map((d) => <span key={d.key} className="pdot" style={{ left: d.left }} />)}
            {fixed.way.map((d) => (
              <button key={d.ph.id} type="button" className="pdot way" style={{ left: d.left, background: d.color }} aria-label={d.label} title={d.label}
                onPointerDown={(e) => e.stopPropagation()} onClick={() => ctl?.clickWayPhoto(d.ph)} />
            ))}
          </div>
          {!ceremony && <div className="playhead" style={{ left: (head / S.scale.width * 100) + '%' }} />}
        </div>
        </div>
        {M.ceremony.length > 0 && (
          <div className="cer">
            <button type="button" className="cerblock" aria-current={ceremony} aria-label="Award ceremony" title="Award ceremony"
              onClick={() => ctl?.goToCeremony()}>{TROPHY}<span>Awards</span></button>
            {ceremony && <div className="playhead" />}
          </div>
        )}
      </div>
    </div>
  )
}
