import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type CSSProperties } from 'react'
import AwardCard from './AwardCard.tsx'
import { PlayerController, type PlayerUi } from './controller.ts'
import { PlayerEngine } from './engine/PlayerEngine.ts'
import type { EpisodeModel } from './episode.ts'
import Hud from './Hud.tsx'
import PhotoPanel from './PhotoPanel.tsx'
import { RULES } from './rules.ts'
import ShareOverlay from './ShareOverlay.tsx'
import Subtitle from './Subtitle.tsx'
import Timeline from './Timeline.tsx'
import './player.css'

const noSubscribe = () => () => {}

function initialUi(M: EpisodeModel): PlayerUi {
  return { t: M.DAY.start, playing: false, view: 'map', active: 'map', photo: null, subtitle: { who: 'Narrator', text: '', seq: 0 },
    fade: false, voice: Object.keys(M.clips).length > 0, hover: null, toast: null, ceremony: false, cerPlaying: false, card: null, share: null }
}

/** The player of one episode: the 3D stage with its HUD, the photo panel and the timeline, and at the end the award
 *  ceremony's card and the share overlay. It creates the engine and the controller on mount and disposes both on
 *  unmount (StrictMode mounts twice; nothing leaks). */
export default function PlayerStage({ M }: { M: EpisodeModel }) {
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

  // The photo panel slides in and out (panelSlideMs) instead of popping: `kept` is the photo it shows, kept through the
  // slide out; `open` follows ui.photo one layout pass later, so the panel is first laid out closed and then slides.
  // Every way of opening or closing a photo goes through ui.photo, so they all get the same slide. Another photo while
  // open only swaps the content.
  const [kept, setKept] = useState(ui.photo)
  const [open, setOpen] = useState(false)
  if (ui.photo && ui.photo !== kept) setKept(ui.photo)
  const want = !!ui.photo
  useLayoutEffect(() => {
    if (want) {
      stageRef.current?.getBoundingClientRect()   // lay the new panel out closed first, so the open state is a transition
      setOpen(true)
      return
    }
    setOpen(false)
    const id = window.setTimeout(() => setKept(null), RULES.panelSlideMs + 50)
    return () => window.clearTimeout(id)
  }, [want])
  const panel = ui.photo ?? kept, shown = open && want

  const isMap = ui.active === 'map', isCer = ui.active === 'ceremony'
  return (
    <section className={'player' + (shown ? ' photo-open' : '')} style={{ '--panel-ms': RULES.panelSlideMs + 'ms' } as CSSProperties}>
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
      {panel && <PhotoPanel M={M} photo={panel} open={shown} ctl={ctl} />}
      <Timeline M={M} t={ui.t} playing={ui.playing || (ui.ceremony && ui.cerPlaying)} voice={ui.voice} ctl={ctl} ceremony={isCer && ui.t >= M.DAY.end - 1} />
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
