import type { PlayerController, PlayerUi } from './controller.ts'
import { modeChipAt, type EpisodeModel } from './episode.ts'
import { fmt, sunAt, sunLabel } from './util.ts'

const ROUTE_ICON = (
  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <circle cx="6" cy="18" r="2" /><circle cx="18" cy="6" r="2" /><path d="M8 18h6a3 3 0 0 0 0-6h-4a3 3 0 0 1 0-6h6" />
  </svg>
)

function SunIcon({ t }: { t: number }) {
  const s = sunAt(t)
  const col = s.after > 0.3 ? '#7f9cc0' : s.elev > 0.5 ? '#f3b48f' : '#e8875a'
  return (
    <span aria-hidden="true">
      <svg width="26" height="26" viewBox="0 0 26 26">
        <circle cx="13" cy="13" r="6" fill={col} />
        {s.after > 0.3 && <circle cx="16" cy="11" r="5" fill="#ffffff" />}
      </svg>
    </span>
  )
}

/** The bar at the top of the stage: back to the map, the place card (or the ceremony's), the trip chip, the clock with the sun. */
export default function Hud({ M, ui, ctl }: { M: EpisodeModel; ui: PlayerUi; ctl: PlayerController | null }) {
  const isMap = ui.active === 'map', isCer = ui.active === 'ceremony'
  const pl = isMap || isCer ? null : M.places.find((p) => p.id === ui.active) ?? null
  const chip = modeChipAt(M, ui.t, ui.active)
  const indoor = !!pl && !pl.outdoor
  // the title is the place's short name; the narrator's longer label goes under it when it says more
  const longer = !!pl && pl.label.toLowerCase() !== pl.name.toLowerCase()
  return (
    <div className="hud">
      {/* back, then a folded map instead of the words "Map of the day"; the words stay as its name */}
      <button className="pill backtomap" type="button" hidden={isMap} aria-label="Map of the day" title="Map of the day" onClick={() => ctl?.backToMap()}>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M15 5l-7 7 7 7" /></svg>
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M9 4 3 6.5v13.5l6-2.5 6 2.5 6-2.5V4l-6 2.5L9 4z" /><path d="M9 4v13.5M15 6.5V20" /></svg>
      </button>
      <div className="placecard" title={pl && longer ? pl.label : undefined}>
        <b>{isCer ? 'Award ceremony' : pl ? pl.name : M.dayName}</b>
        <span>{isCer ? M.dayName + ' · ' + M.ceremony.length + ' stars to give'
          : pl ? (longer ? pl.label : pl.sub) + ' · ' + fmt(pl.from) + ' to ' + fmt(pl.to) : [M.city, M.places.length + ' places', M.photoCount + ' photos'].filter(Boolean).join(' · ')}</span>
      </div>
      {chip && (
        <div className="modechip">
          <span className="modeicon" style={{ background: 'var(--accent)' }}>{ROUTE_ICON}</span>
          <div><b>{chip.title}</b><span>{chip.sub}</span></div>
        </div>
      )}
      <div className="clock">
        <SunIcon t={ui.t} />
        <div style={{ display: 'flex', flexDirection: 'column' }}><b>{fmt(ui.t)}</b><span>{sunLabel(ui.t, indoor)}</span></div>
      </div>
    </div>
  )
}
