import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import AwardCard from './AwardCard.tsx'
import { PlayerController, type PlayerUi } from './controller.ts'
import { PlayerEngine } from './engine/PlayerEngine.ts'
import type { EpisodeModel } from './episode.ts'
import Hud from './Hud.tsx'
import PhotoPanel from './PhotoPanel.tsx'
import ShareOverlay from './ShareOverlay.tsx'
import Subtitle from './Subtitle.tsx'
import Timeline from './Timeline.tsx'
import './player.css'

const noSubscribe = () => () => {}

function initialUi(M: EpisodeModel): PlayerUi {
  return { t: M.DAY.start, playing: false, view: 'map', active: 'map', photo: null, subtitle: { who: 'Narrator', text: '', seq: 0 },
    fade: false, voice: false, hover: null, toast: null, ceremony: false, card: null, share: null }
}

/** The player of one episode: the 3D stage with its HUD, the photo panel and the timeline, and at the end the award
 *  ceremony's card and the share overlay. It creates the engine and the controller on mount and disposes both on
 *  unmount (StrictMode mounts twice; nothing leaks). */
export default function PlayerStage({ M, onGenre }: { M: EpisodeModel; onGenre: (g: string) => void }) {
  const stageRef = useRef<HTMLDivElement>(null)
  const [ctl, setCtl] = useState<PlayerController | null>(null)
  const [fallback] = useState(() => initialUi(M))
  const ui = useSyncExternalStore(ctl ? ctl.subscribe : noSubscribe, ctl ? ctl.getSnapshot : () => fallback)

  useEffect(() => {
    const c = new PlayerController(M)
    const e = new PlayerEngine(stageRef.current!, M, {
      onPlaceClick: (id) => c.clickPlace(id),
      onPoleClick: (pole) => c.clickPole(pole),
      onWayPhotoClick: (ph) => c.clickWayPhoto(ph),
      onHover: (h) => c.setHover(h),
      onUserMove: () => c.userMoved(),
    })
    c.attach(e)
    setCtl(c)
    const onKey = (ev: KeyboardEvent) => { if (ev.key === 'Escape') c.escape() }
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('keydown', onKey)
      c.dispose()
      e.dispose()
      setCtl(null)
    }
  }, [M])

  const isMap = ui.active === 'map', isCer = ui.active === 'ceremony'
  return (
    <section className="player">
      <div className="stage" ref={stageRef}>
        {/* the engine puts its canvas here, first */}
        <div className={'fade' + (ui.fade ? ' on' : '')} />
        <Hud M={M} ui={ui} ctl={ctl} />
        <div className="hint" hidden={isCer}>{isMap ? 'Drag to turn · scroll to zoom · click a place to go in' : 'Drag to turn · zoom out to see the walls · click a violet pole'}</div>
        {ui.hover && <div className="tip" style={{ left: ui.hover.x, top: ui.hover.y }}>{ui.hover.text}</div>}
        {ui.card && <AwardCard card={ui.card} ctl={ctl} />}
        <div className="maponly" hidden={!isMap}>Map data © OpenStreetMap contributors</div>
        <Subtitle {...ui.subtitle} />
      </div>
      {ui.photo && <PhotoPanel M={M} photo={ui.photo} ctl={ctl} />}
      <Timeline M={M} t={ui.t} playing={ui.playing} voice={ui.voice} ctl={ctl} onGenre={(g) => { ctl?.pause(); onGenre(g) }} />
      {ui.share && <ShareOverlay M={M} share={ui.share} ctl={ctl} />}
      {ui.toast && <Toast key={ui.toast.seq} text={ui.toast.text} />}
    </section>
  )
}

function Toast({ text }: { text: string }) {
  const [on, setOn] = useState(true)
  useEffect(() => { const id = window.setTimeout(() => setOn(false), 2400); return () => window.clearTimeout(id) }, [])
  return on ? <div className="toast" role="status">{text}</div> : null
}
