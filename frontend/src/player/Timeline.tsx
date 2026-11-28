import { useMemo, useRef, type PointerEvent } from 'react'
import type { PlayerController } from './controller.ts'
import type { EpisodeModel } from './episode.ts'
import { clamp, fmt, skyColor, sunAt } from './util.ts'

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
}

const TROPHY = (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M7 4h10v5a5 5 0 0 1-10 0z" /><path d="M7 6H4.5a2.5 2.5 0 0 0 2.6 4.4M17 6h2.5a2.5 2.5 0 0 1-2.6 4.4" /><path d="M12 14v4M8 21h8M9.5 18h5" />
  </svg>
)

/** Controls (previous, play, next, sound) and the chapter bar with the sky of the day, photo dots and
 *  the playhead. The photos taken on the way sit on their trip as dots in
 *  the photographer's colour, where the group passes them; clicking one opens it. After the day's end, set apart by a
 *  gap, the award ceremony's block: clicking it goes to the ceremony, and the playhead sits on it while it's on. */
export default function Timeline({ M, t, playing, voice, ctl, ceremony }: Props) {
  const { DAY } = M
  const chaptersRef = useRef<HTMLDivElement>(null)
  const drag = useRef(false)
  const pct = (x: number) => ((x - DAY.start) / (DAY.end - DAY.start) * 100) + '%'

  const fixed = useMemo(() => {
    const pc = (x: number) => ((x - DAY.start) / (DAY.end - DAY.start) * 100) + '%'
    const ticks: string[] = []
    for (let h = DAY.start / 60; h <= DAY.end / 60; h += 2) ticks.push(String(h).padStart(2, '0') + ':00')
    const stops: string[] = []
    for (let i = 0; i <= 12; i++) { const x = DAY.start + (DAY.end - DAY.start) * i / 12, s = sunAt(x); stops.push('#' + skyColor(s.p, s.after).getHexString() + ' ' + (i / 12 * 100) + '%') }
    const chaps = [
      ...M.places.map((pl) => ({ key: pl.id, from: pl.from, to: pl.to, label: pl.name + ' · ' + fmt(pl.from), color: pl.color as string | undefined, travel: false })),
      ...M.travels.map((g, i) => ({ key: 'travel' + i, from: g.from, to: g.to, label: '', color: undefined, travel: true })),
    ].map((c) => ({ ...c, left: pc(c.from), width: 'calc(' + pc(c.to) + ' - ' + pc(c.from) + ')' }))
    const dots = M.allPhotos.map((ph) => ({ key: ph.id, left: pc(ph.time) }))
    const way = M.wayPhotos.map((ph) => ({ ph, left: pc(ph.way!.t), color: M.P[ph.by]?.color, label: 'Photo on the way by ' + (M.P[ph.by]?.name ?? ph.by) + ' · ' + ph.t }))
    return { ticks, sky: 'linear-gradient(90deg,' + stops.join(',') + ')', chaps, dots, way }
  }, [M, DAY])

  // drag anywhere on the bar to move through the day
  const toT = (e: PointerEvent) => { const r = chaptersRef.current!.getBoundingClientRect(); return DAY.start + clamp((e.clientX - r.left) / r.width, 0, 1) * (DAY.end - DAY.start) }
  const down = (e: PointerEvent<HTMLDivElement>) => { drag.current = true; e.currentTarget.setPointerCapture(e.pointerId); ctl?.scrubTo(toT(e), true) }
  const move = (e: PointerEvent<HTMLDivElement>) => { if (drag.current) ctl?.scrubTo(toT(e), false) }
  const up = () => { drag.current = false }

  return (
    <div className="card timeline">
      <div className="controls">
        <button className="ctl" type="button" aria-label={ceremony ? 'Previous award' : 'Previous place'} onClick={() => ctl?.prevChapter()}>{icon('M6 5v14M19 5l-9 7 9 7z')}</button>
        <button className="play" type="button" aria-label={(playing ? 'Pause ' : 'Play ') + (ceremony ? 'ceremony' : 'walkthrough')} onClick={() => ctl?.togglePlay()}>
          <svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true">
            {playing
              ? <><rect x="6" y="5" width="4" height="14" rx="1" fill="#fff" /><rect x="14" y="5" width="4" height="14" rx="1" fill="#fff" /></>
              : <path d="M8 5l12 7-12 7z" fill="#fff" />}
          </svg>
        </button>
        <button className="ctl" type="button" aria-label={ceremony ? 'Next award' : 'Next place'} onClick={() => ctl?.nextChapter()}>{icon('M18 5v14M5 5l9 7-9 7z')}</button>
        <button className="ctl sound" type="button" aria-pressed={voice} aria-label="Sound: narrator voice and effects" onClick={() => ctl?.toggleVoice()}>
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M4 9v6h4l5 4V5L8 9z" /><path d="M16 9a4 4 0 0 1 0 6M19 6a8 8 0 0 1 0 12" /></svg>
        </button>
      </div>
      <div className="track">
        <div className="day" onPointerDown={down} onPointerMove={move} onPointerUp={up}>
          <div className="ticks">{fixed.ticks.map((s) => <span key={s}>{s}</span>)}</div>
          <div className="chapters" ref={chaptersRef}>
            <div className="sky" style={{ background: fixed.sky }} />
            {fixed.chaps.map((c) => (
              <div key={c.key} className={'chap' + (c.travel ? ' travel' : '')} style={{ left: c.left, width: c.width, background: c.color }}
                aria-current={String(!ceremony && t >= c.from && t <= c.to) as 'true' | 'false'}>{c.label}</div>
            ))}
            {fixed.dots.map((d) => <span key={d.key} className="pdot" style={{ left: d.left }} />)}
            {fixed.way.map((d) => (
              <button key={d.ph.id} type="button" className="pdot way" style={{ left: d.left, background: d.color }} aria-label={d.label} title={d.label}
                onPointerDown={(e) => e.stopPropagation()} onClick={() => ctl?.clickWayPhoto(d.ph)} />
            ))}
          </div>
          {!ceremony && <div className="playhead" style={{ left: pct(t) }} />}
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
