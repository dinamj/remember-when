import { useEffect, useRef } from 'react'
import { useParams } from 'react-router-dom'
import { copyText, shareOrigin } from '../links.ts'
import type { PlayerController, ShareUi } from './controller.ts'
import type { EpisodeModel } from './episode.ts'

const length = (s: number) => Math.floor(s / 60) + ' min ' + Math.round(s % 60) + ' s'

/** "The episode is ready": the poster from the last award's photo, Save as video, Copy link, Watch again and Explore
 *  the day. */
export default function ShareOverlay({ M, share, ctl }: { M: EpisodeModel; share: ShareUi; ctl: PlayerController | null }) {
  const dayId = useParams().dayId ?? ''
  const first = useRef<HTMLButtonElement>(null)
  useEffect(() => { first.current?.focus() }, [])

  const copy = async () => {
    const url = shareOrigin() + '/d/' + encodeURIComponent(dayId) + '/play?genre=' + encodeURIComponent(M.genre)
    ctl?.toast(await copyText(url) ? 'Episode link copied' : url)
  }

  return (
    <div className="overlay" role="dialog" aria-modal="true" aria-labelledby="shTitle">
      <div className="share">
        <div className="eyebrow">The episode is ready</div>
        <h2 id="shTitle">{M.dayName}</h2>
        <div className="poster">
          {share.photo && <img alt="Cover of the episode" src={share.photo} />}
          <div className="ttl"><span style={{ fontSize: 13 }}>A Lore episode{M.seconds ? ' · ' + length(M.seconds) : ''}</span><b>{M.dayName}</b></div>
        </div>
        {share.bar !== null && <div className="bar" style={{ height: 8 }}><i style={{ width: share.bar + '%' }} /></div>}
        <span className="muted" style={{ fontSize: 13 }} aria-live="polite">{share.note}</span>
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <button className="btn primary" type="button" ref={first} disabled={share.busy} onClick={() => void ctl?.saveVideo()}>Save as video</button>
          <button className="btn" type="button" onClick={() => void copy()}>Copy link</button>
          <span className="spacer" />
          <button className="btn" type="button" disabled={share.busy} onClick={() => ctl?.watchAgain()}>Watch again</button>
          <button className="btn" type="button" onClick={() => ctl?.closeShare()}>Explore the day</button>
        </div>
      </div>
    </div>
  )
}
