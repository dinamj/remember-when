import type { PlayerController } from './controller.ts'
import type { EpisodeModel, PPole } from './episode.ts'

const chevron = (d: string) => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={d} /></svg>
)

/** The photo of a pole, on the right of the stage (a bottom sheet on phones). `open` slides
 *  it in; it stays mounted, closed, while it slides out (PlayerStage). No "Photo 1 of 3 · by … · time" row under the
 *  title and no thumbnails under the photo: the arrows on the photo show when there is another, the time
 *  sits in the "by" chip. The narrator's line looks like the map's (base.css .say). A trip's photos taken on the way
 *  come as one pole too (pole.travel set): titled by the trip, with their caption instead of a narrator line. */
export default function PhotoPanel({ M, photo, open, ctl }: { M: EpisodeModel; photo: { pole: PPole; k: number }; open: boolean; ctl: PlayerController | null }) {
  const { pole, k } = photo
  const ph = pole.photos[k]
  const name = (id: string) => M.P[id]?.name ?? id
  return (
    <aside className={'card photo-panel' + (open ? ' open' : '')} aria-label="Photo" aria-hidden={!open}>
      <header>
        <h2>{pole.travel != null ? pole.title : 'Pole ' + (pole.index + 1) + ' · ' + pole.title}</h2>
        <button className="iconbtn" type="button" aria-label="Close photo" onClick={() => ctl?.panelClose()}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
        </button>
      </header>
      <div className="photo">
        <img src={ph.url} alt={'Photo by ' + name(ph.by) + ' at ' + ph.t + ': ' + ph.people.map(name).join(' and ')} />
        <button className="nav prev" type="button" aria-label="Previous photo" disabled={k === 0} onClick={() => ctl?.panelGo(k - 1)}>{chevron('M15 5l-7 7 7 7')}</button>
        <button className="nav next" type="button" aria-label="Next photo" disabled={k === pole.photos.length - 1} onClick={() => ctl?.panelGo(k + 1)}>{chevron('M9 5l7 7-7 7')}</button>
      </div>
      {ph.way
        ? ph.caption && <p className="say flat other"><span><span className="who">Taken on the way</span> {ph.caption}</span></p>
        : <p className="say flat"><span className="cue" aria-hidden="true" /><span><span className="sr">Narrator: </span>{ph.line}</span></p>}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        {ph.people.map((id) => (
          <span key={id} className="chip"><span className="dot" style={{ background: M.P[id]?.color }} />{name(id)}</span>
        ))}
        <span className="chip" style={{ paddingLeft: 10, color: 'var(--muted)', fontWeight: 500 }}>by {name(ph.by)} · {ph.t}</span>
      </div>
    </aside>
  )
}
