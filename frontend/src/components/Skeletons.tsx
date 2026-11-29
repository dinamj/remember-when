import type { CSSProperties, ReactNode } from 'react'
import { Route, Routes, useParams } from 'react-router-dom'
import { roomShape, savedGenres } from '../cache.ts'
import { lastDayCount } from './dayCount.ts'

/** Loading skeletons: grey shapes of each screen's real layout while its data loads, so the screen
 *  feels faster and nothing jumps when the data arrives. They use the real screens' classes (same card sizes, grid and
 *  spacing at every width); styles/skeleton.css only adds the grey and the shimmer. Static words (eyebrows, panel
 *  titles) stay real text. */

/** A grey text line inside a real text element (it takes that element's font size and line height). */
export function SkText({ w, tone }: { w: number | string; tone?: 'on-bg' | 'on-night' }) {
  return <span className={'sk sk-t' + (tone ? ' ' + tone : '')} style={{ width: w }} />
}

/** A grey block with its own size (buttons, tiles, squares). */
function SkBlock({ className = '', style }: { className?: string; style?: CSSProperties }) {
  return <span className={'sk ' + className} style={style} />
}

/** The wrapper: screen readers hear "Loading…" once, not the shapes. */
function Loading({ label = 'Loading…', children }: { label?: string; children: ReactNode }) {
  return (
    <>
      <span className="sk-sr" role="status">{label}</span>
      <div aria-hidden="true" className="sk-quiet" style={{ display: 'contents' }}>{children}</div>
    </>
  )
}

const range = (n: number) => Array.from({ length: n }, (_, i) => i)

// ---------------------------------------------------------------- Your days

/** A day card's foot while its people and counts load: four faces and the pills (places for a built day, photos),
 *  which wrap to a second line on a phone like the real ones. Also used by the real card. */
export function DayCardFootSkeleton({ built = true }: { built?: boolean }) {
  return (
    <div className="daycard-foot" aria-hidden="true">
      <span className="faces">
        {range(4).map((i) => <SkBlock key={i} className="face sk-round" />)}
      </span>
      {built && <span className="daycard-pill"><SkText w={40} /></span>}
      <span className="daycard-pill"><SkText w={48} /></span>
    </div>
  )
}

/** The grid of cover cards (the page's header is real: it doesn't depend on the data). */
export function DaysGridSkeleton() {
  return (
    <Loading label="Loading your days…">
      <ul className="days-grid">
        {range(lastDayCount()).map((i) => (
          <li key={i} className="daycard sk-card">
            <div className="daycard-cover" />
            <div className="daycard-body">
              <h2><SkText w={i % 2 ? '58%' : '72%'} /></h2>
              <div className="daycard-date"><SkText w="46%" /></div>
              <DayCardFootSkeleton />
            </div>
          </li>
        ))}
      </ul>
    </Loading>
  )
}

/** Your days before the API's config is in (App.tsx): the page's header and the grid. */
function DaysSkeleton() {
  return (
    <div className="wrap days-page">
      <header className="days-head">
        <div>
          <h1>Your days</h1>
        </div>
      </header>
      <DaysGridSkeleton />
    </div>
  )
}

// ---------------------------------------------------------------- Room

/** Grey photo squares, as many as the person has (their count is known before the photos are). */
export function ThumbsSkeleton({ count }: { count: number }) {
  if (count <= 0) return null
  return (
    <div className="thumbs" aria-hidden="true">
      {range(Math.min(count, 48)).map((i) => <SkBlock key={i} className="thumb" />)}
    </div>
  )
}

/** The narrator tiles before the genres are in (there are 5); `one`: the single chosen tile a guest or a built day
 *  shows. */
export function GenresSkeleton({ one = false }: { one?: boolean }) {
  if (one) {
    return (
      <div className="genre chosen sk-genre" aria-hidden="true">
        <b><SkText w="50%" /></b>
        <span><SkText w="92%" /> <SkText w="70%" /></span>
      </div>
    )
  }
  return (
    <div className="genres" aria-hidden="true">
      {range(5).map((i) => (
        <div key={i} className="genre sk-genre">
          <b><SkText w={i % 2 ? '52%' : '64%'} /></b>
          <span><SkText w="92%" /> <SkText w="70%" /></span>
        </div>
      ))}
    </div>
  )
}

/** The Room: the head, invite, who's in, the narrator box, your photos, the narrator style and the build bar. Drawn
 *  from the shape the Room had last time on this browser (cache.ts RoomShape): the same blocks, rows, texts and
 *  buttons, so nothing moves when the day comes in. Without one (the first visit) it guesses a host's unbuilt day. */
export function RoomSkeleton() {
  const dayId = useParams().dayId ?? ''
  const shape = roomShape(dayId)
  const genres = savedGenres()
  const host = shape?.host ?? true
  const built = shape?.built ?? false
  const pickable = shape?.pickable ?? true
  const chosen = genres.find((g) => g.id === shape?.genre)
  return (
    <Loading label="Loading the room…">
      <div className="wrap" style={{ paddingBottom: 0 }}>
        <div className="room-head">
          <div style={{ minWidth: 0 }}>
            <h1>{shape ? shape.title : <SkText w={300} tone="on-bg" />}</h1>
            <div className="muted"><SkText w={250} tone="on-bg" /></div>
            <div className="whoami muted">
              {shape ? <>You are <b style={{ color: 'var(--ink)' }}>{shape.me}</b></> : <span><SkText w={110} tone="on-bg" /></span>}
            </div>
          </div>
          <div className="muted" style={{ fontSize: 13, maxWidth: 380, width: shape ? undefined : '100%', lineHeight: 1.5 }}>
            {shape ? shape.hostNote : <><SkText w="96%" tone="on-bg" /><br /><SkText w="60%" tone="on-bg" /></>}
          </div>
        </div>
        <div className="room-grid">
          <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
            {(shape?.invite ?? true) && (
              <div className="card panel">
                <h2>Invite friends</h2>
                <div className="invite">
                  <SkBlock className="qr" />
                  <div className="invite-side">
                    <p className="muted">Friends scan the code or open the link to add their photos.</p>
                    <div className="invite-actions">
                      <SkBlock className="btn" style={{ border: 0 }} />
                      {typeof navigator.share === 'function' && <SkBlock className="btn invite-share" style={{ border: 0 }} />}
                    </div>
                  </div>
                </div>
              </div>
            )}
            <div className="card panel">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
                <h2>Who's in</h2>
                <span className="muted" style={{ fontSize: 13 }}><SkText w={60} /></span>
              </div>
              <div className="people">
                {range(shape?.people ?? 4).map((i) => (
                  <div className="person" key={i}>
                    <SkBlock className="avatar sk-round" />
                    <div>
                      <div className="name"><SkText w={i % 2 ? 70 : 92} /></div>
                      <div className="status"><SkText w={120} /></div>
                    </div>
                    <span className="count"><SkText w={18} /></span>
                  </div>
                ))}
              </div>
            </div>
            <div className="teaser">
              <SkBlock className="on-night" style={{ width: 28, height: 28, borderRadius: 10, flexShrink: 0 }} />
              <div style={{ flex: 1 }}>
                <div className="who">Narrator, warming up</div>
                <div style={{ lineHeight: 1.5 }}>
                  {shape ? `“${shape.teaser}”` : <><SkText w="90%" tone="on-night" /> <SkText w="55%" tone="on-night" /></>}
                </div>
              </div>
            </div>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
            <div className="card panel">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', flexWrap: 'wrap', gap: 8 }}>
                <h2>{shape ? `Your photos, ${shape.me}` : <SkText w={190} />}</h2>
                <span className="muted" style={{ fontSize: 13 }}>{shape?.photoLine ?? ((shape?.myPhotos ?? 1) > 0 && <SkText w={150} />)}</span>
              </div>
              {/* the drop zone's words don't depend on the data: real text, only the button is grey */}
              <div className="drop">
                <svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                  <rect x="3" y="5" width="18" height="14" rx="2" />
                  <circle cx="9" cy="10" r="2" />
                  <path d="M21 16l-5-5-8 8" />
                </svg>
                <div style={{ flex: 1 }}>
                  <div style={{ fontWeight: 700, fontSize: 16 }}>Drop photos here or click to choose</div>
                  <div className="muted" style={{ fontSize: 13, marginTop: 2 }}>Straight from your camera roll, so time and place are kept.</div>
                </div>
                <SkBlock className="btn sk-btn" style={{ minWidth: 150, border: 0 }} />
              </div>
              <ThumbsSkeleton count={shape?.myPhotos ?? 8} />
              {!!shape?.missing && <MissingWarning count={shape.missing} />}
            </div>
            <div className="card panel">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', flexWrap: 'wrap', gap: 8 }}>
                <h2>Narrator</h2>
                <span className="muted" style={{ fontSize: 13 }}><SkText w={200} /></span>
              </div>
              {pickable && genres.length ? (
                <div className="genres">
                  {genres.map((g) => (
                    <div key={g.id} className="genre sk-genre"><b>{g.title}</b><span>{g.blurb}</span></div>
                  ))}
                </div>
              ) : !pickable && chosen ? (
                <div className="genre chosen sk-genre"><b>{chosen.title}</b><span>{chosen.blurb}</span></div>
              ) : (
                <GenresSkeleton one={!pickable} />
              )}
            </div>
          </div>
        </div>
        <div className="buildbar">
          {host ? (
            <>
              <SkBlock className="btn big sk-btn on-bg" style={{ border: 0, minWidth: 200 }} />
              {built && <SkBlock className="btn big sk-btn on-bg" style={{ border: 0, minWidth: 200 }} />}
            </>
          ) : (
            <>
              <span className="muted buildnote">{shape?.guestNote ?? <SkText w={240} tone="on-bg" />}</span>
              {built && <SkBlock className="btn big sk-btn on-bg" style={{ border: 0, minWidth: 200 }} />}
            </>
          )}
        </div>
      </div>
    </Loading>
  )
}

/** The Room's warning about photos without time or place (Room.tsx shows the same words). */
export function MissingWarning({ count }: { count: number }) {
  return (
    <div className="warnbox">
      <b>{count === 1 ? '1 photo has' : `${count} photos have`} no time or place.</b> They look like screenshots or photos
      from a messenger. We still use them, but they won't appear on the map.
    </div>
  )
}

// ---------------------------------------------------------------- Build

/** The Build screen. `built`: the progress layout (the diorama and the card with the four stages, which a built day
 *  shows as done); otherwise the start card alone. */
export function BuildSkeleton({ built = true }: { built?: boolean }) {
  return (
    <Loading label="Loading the build…">
      <section className="build">
        {built && <div className="preview-diorama build-stage sk-stage" />}
        <div className="card">
          <div className="eyebrow"><SkText w={130} /></div>
          <h1 style={{ fontSize: 32 }}><SkText w="62%" /></h1>
          {built ? (
            <ol className="steps">
              {range(4).map((i) => (
                <li key={i}>
                  <span className="ic" />
                  <span className="txt"><span className="name"><SkText w={[170, 190, 160, 140][i]} /></span></span>
                </li>
              ))}
            </ol>
          ) : (
            <>
              <div className="muted"><SkText w={200} /></div>
              {/* the host's "builds left" sentence (Build.tsx allowance()), as grey bars that wrap like it */}
              <div className="muted"><span className="sk-ghost">3 of 3 builds left on this account. This build uses one.</span></div>
            </>
          )}
          <div className="build-actions">
            <SkBlock className="btn big sk-btn" style={{ width: 'min(100%, 320px)', border: 0 }} />
            <div className="more">
              <SkBlock className="btn sk-btn" style={{ width: 160, border: 0 }} />
            </div>
          </div>
        </div>
      </section>
    </Loading>
  )
}

// ---------------------------------------------------------------- Player

/** The player: the map stage with its place card and clock, and the timeline card under it. */
export function PlayerSkeleton() {
  return (
    <Loading label="Loading the episode…">
      <section className="player sk-player">
        <div className="stage">
          <div className="hud">
            <div className="placecard">
              <b><SkText w={130} /></b>
              <span><SkText w={84} /></span>
            </div>
            <div className="clock">
              <SkBlock className="sk-round" style={{ width: 22, height: 22 }} />
              <div style={{ display: 'flex', flexDirection: 'column' }}>
                <b><SkText w={52} /></b>
                <span><SkText w={44} /></span>
              </div>
            </div>
          </div>
        </div>
        <div className="card timeline">
          <div className="controls">
            <span className="ctl" />
            <span className="play" />
            <span className="ctl" />
            <span className="ctl sound" />
          </div>
          <div className="track">
            <div className="day">
              <div className="dayin">
                <div className="ticks">
                  {['0%', '28%', '55%', '80%'].map((left) => <SkBlock key={left} style={{ left }} />)}
                </div>
                <SkBlock className="chapters" />
              </div>
            </div>
            <div className="cer">
              <span className="cerblock" />
            </div>
          </div>
        </div>
      </section>
    </Loading>
  )
}

// ---------------------------------------------------------------- before the app has started

/** While the app starts (the API's config and the stored login, App.tsx): the skeleton of the screen the URL opens. */
export function RouteSkeleton() {
  return (
    <Routes>
      <Route path="/days" element={<DaysSkeleton />} />
      <Route path="/d/:dayId" element={<RoomSkeleton />} />
      <Route path="/d/:dayId/build" element={<BuildSkeleton />} />
      <Route path="/d/:dayId/play" element={<PlayerSkeleton />} />
      <Route path="*" element={<div className="wrap muted">Loading…</div>} />
    </Routes>
  )
}
