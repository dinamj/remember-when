import type { PlayerController } from './controller.ts'
import type { EpisodeModel, PPole } from './episode.ts'

const chevron = (d: string) => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={d} /></svg>
)

/** The photo of a pole, on the right of the stage (a bottom sheet on phones). `open` slides
 *  it in; it stays mounted, closed, while it slides out (PlayerStage). A trip's
 *  photos taken on the way come as one pole too (pole.travel set): titled by the trip, with their caption instead of a
 *  narrator line. */
export default function PhotoPanel({ M, photo, open, ctl }: { M: EpisodeModel; photo: { pole: PPole; k: number }; open: boolean; ctl: PlayerController | null }) {
  const { pole, k } = photo
  const ph = pole.photos[k]
  const name = (id: string) => M.P[id]?.name ?? id
  return (
    <aside className={'card photo-panel' + (open ? ' open' : '')} aria-label="Photo" aria-hidden={!open}>
      <header>
        <div>
          <h2>{pole.travel != null ? pole.title : 'Pole ' + (pole.index + 1) + ' · ' + pole.title}</h2>
          <div className="muted" style={{ fontSize: 13, marginTop: 2 }}>{'Photo ' + (k + 1) + ' of ' + pole.photos.length + ' · by ' + name(ph.by) + ' · ' + ph.t}</div>
        </div>
        <button className="iconbtn" type="button" aria-label="Close photo" onClick={() => ctl?.panelClose()}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
        </button>
      </header>
      <div className="photo">
        <img src={ph.url} alt={'Photo by ' + name(ph.by) + ' at ' + ph.t + ': ' + ph.people.map(name).join(' and ')} />
        <button className="nav prev" type="button" aria-label="Previous photo" disabled={k === 0} onClick={() => ctl?.panelGo(k - 1)}>{chevron('M15 5l-7 7 7 7')}</button>
        <button className="nav next" type="button" aria-label="Next photo" disabled={k === pole.photos.length - 1} onClick={() => ctl?.panelGo(k + 1)}>{chevron('M9 5l7 7-7 7')}</button>
      </div>
      <div className="pthumbs">
        {pole.photos.map((p2, i) => (
          <button key={p2.id} type="button" aria-current={String(i === k) as 'true' | 'false'} aria-label={'Photo ' + (i + 1)} onClick={() => ctl?.panelGo(i)}>
            <img alt="" src={p2.thumb} />
          </button>
        ))}
      </div>
      {ph.way
        ? <div className="narr"><div className="who">Taken on the way</div><div style={{ lineHeight: 1.5 }}>{ph.caption}</div></div>
        : <div className="narr"><div className="who">Narrator</div><div style={{ lineHeight: 1.5 }}>{'“' + ph.line + '”'}</div></div>}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        {ph.people.map((id) => (
          <span key={id} className="chip"><span className="dot" style={{ background: M.P[id]?.color }} />{name(id)}</span>
        ))}
        <span className="chip" style={{ paddingLeft: 10, color: 'var(--muted)', fontWeight: 500 }}>by {name(ph.by)}</span>
      </div>
    </aside>
  )
}
