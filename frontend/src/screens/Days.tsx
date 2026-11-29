import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { getDay, listMyDays, steadyUrl, type Day, type MyDay, type PaletteColor } from '../api.ts'
import { cacheDay, cacheDayList, cachedDay, cachedDayList } from '../cache.ts'
import { rememberDayCount } from '../components/dayCount.ts'
import { notInDemo } from '../demo.ts'
import { DayCardFootSkeleton, DaysGridSkeleton } from '../components/Skeletons.tsx'
import { coverFor, lastCover, type Cover } from '../dayCovers.ts'
import { formatDate, initials, plural } from '../format.ts'
import { isHost } from '../me.ts'
import { supabaseMode } from '../session.ts'
import { releaseCoverRenderer } from '../three/dayCover.ts'
import { useAccount } from '../useAccount.ts'
import { usePalette } from '../useDay.ts'

/** How many faces a card shows before "+N". */
const FACES = 4

/** "Your days": its own page, opened from the top bar. The days this login hosts or joined (Supabase),
 *  every day on this computer (local), as cards: a cover (dayCovers.ts), the name, the date, who was there and a few
 *  quiet counts. The card opens the day's Room; a built day also offers "Watch". */
export default function Days() {
  const { account } = useAccount()
  const userId = account?.userId
  // the demo account makes no days: New day explains that instead (components/NotInDemo.tsx)
  const onNew = (e: { preventDefault: () => void }) => {
    if (!account?.demo) return
    e.preventDefault()
    notInDemo('Creating a day')
  }
  const palette = usePalette()
  // the list and details from earlier in this page load at once (cache.ts), refreshed below
  const [days, setDays] = useState<MyDay[] | null>(cachedDayList)
  const [error, setError] = useState<string | null>(null)
  const [details, setDetails] = useState<Record<string, Day>>(() =>
    Object.fromEntries((cachedDayList() ?? []).flatMap((d) => { const c = cachedDay(d.id); return c ? [[d.id, c]] : [] })),
  )
  /** days whose details failed to load: their cards drop the grey foot */
  const [noDetail, setNoDetail] = useState<Record<string, true>>({})
  // the covers drawn last time at once for a list already known (they carry the places count of the card's pill)
  const [covers, setCovers] = useState<Record<string, Cover>>(() =>
    Object.fromEntries((cachedDayList() ?? []).flatMap((d) => { const c = lastCover(d.id); return c ? [[d.id, c]] : [] })),
  )

  useEffect(() => {
    if (supabaseMode() && !userId) return   // signed out: the landing page replaces this screen
    let alive = true
    setError(null)
    listMyDays()
      .then((list) => {
        if (!alive) return
        setDays(list)
        cacheDayList(list)
        rememberDayCount(list.length)
        // the covers drawn last time at once, then per day its people and counts, and its cover checked (drawn
        // anew after a new build; the drawing itself goes one at a time, three/dayCover.ts)
        const last = Object.fromEntries(list.map((d) => [d.id, lastCover(d.id)]).filter(([, c]) => c))
        setCovers((was) => ({ ...last, ...was }))
        for (const { id } of list) {
          getDay(id)
            .then(async (d) => {
              cacheDay(d)
              if (!alive) return
              setDetails((was) => ({ ...was, [id]: d }))
              const c = await coverFor(d)
              if (alive) setCovers((was) => ({ ...was, [id]: c }))
            })
            .catch(() => alive && setNoDetail((was) => ({ ...was, [id]: true })))   // that card stays without people; its link still works
        }
      })
      .catch((err) => alive && setError(err instanceof Error ? err.message : String(err)))
    return () => {
      alive = false
    }
  }, [userId])

  useEffect(() => releaseCoverRenderer, [])

  return (
    <div className="wrap days-page">
      <header className="days-head">
        <div>
          <h1>Your days</h1>
        </div>
        {!!days?.length && (
          // phone: a round floating button at the bottom right, only the plus (App.css .days-new)
          <Link className="btn days-new" to="/" aria-label="New day" onClick={onNew}>
            <PlusIcon />
            <span className="days-new-label">New day</span>
          </Link>
        )}
      </header>
      {error ? (
        <p className="muted">Your days can't be loaded right now. {error}</p>
      ) : days === null ? (
        <DaysGridSkeleton />
      ) : !days.length ? (
        <div className="card days-empty">
          <h2>No days yet</h2>
          <p className="muted">Start one, invite your friends, and the day you spent together turns into an episode.</p>
          <div>
            <Link className="btn primary" to="/" onClick={onNew}>
              <PlusIcon />
              Create a day
            </Link>
          </div>
        </div>
      ) : (
        <ul className="days-grid">
          {days.map((d) => (
            <DayCard key={d.id} day={d} detail={details[d.id]} loading={!noDetail[d.id] && !(details[d.id] && covers[d.id])} cover={covers[d.id]} palette={palette} />
          ))}
        </ul>
      )}
    </div>
  )
}

/** The create buttons' plus, in the top bar's icon style (a 24-grid stroke in currentColor). */
function PlusIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true" style={{ flexShrink: 0 }}>
      <path d="M12 5v14M5 12h14" />
    </svg>
  )
}

function DayCard({ day, detail, loading, cover, palette }: { day: MyDay; detail?: Day; loading: boolean; cover?: Cover; palette: PaletteColor[] }) {
  const host = day.is_host ?? isHost(day.id)
  const people = detail?.people ?? []
  const photos = people.reduce((n, p) => n + p.photo_count, 0)
  const colorOf = (name: string) => palette.find((c) => c.name === name)
  const badges = [
    cover?.places ? plural(cover.places, 'place') : null,
    detail ? plural(photos, 'photo') : null,
  ].filter(Boolean) as string[]
  return (
    <li className="daycard">
      <div className={`daycard-cover${cover ? ' ready' : ''}`}>
        {cover && <img src={cover.src} alt="" loading="lazy" decoding="async" className={cover.kind} />}
      </div>
      <div className="daycard-body">
        <h2>
          {/* the card's one link: it covers the whole card (::after), so the card opens the day */}
          <Link className="daycard-link" to={`/d/${day.id}`}>
            {day.name}
          </Link>
        </h2>
        <div className="daycard-date">
          {formatDate(day.date)}
          {host ? ' · host' : supabaseMode() ? ' · guest' : ''}
        </div>
        {/* while its people and counts load, a grey foot keeps the card's height */}
        {loading ? <DayCardFootSkeleton built={day.built} /> : (people.length > 0 || badges.length > 0) && (
          <div className="daycard-foot">
            {people.length > 0 && (
              <span className="faces" aria-label={`${plural(people.length, 'person', 'people')}: ${people.map((p) => p.name).join(', ')}`}>
                {people.slice(0, FACES).map((p) => {
                  const c = colorOf(p.color)
                  const selfie = steadyUrl(`${day.id}/selfie/${p.id}`, p.selfie_url)
                  return (
                    <span
                      key={p.id}
                      className="face"
                      title={p.name}
                      style={{
                        background: selfie ? `center / cover no-repeat url("${selfie}"), ${c?.hex ?? 'var(--line-2)'}` : (c?.hex ?? 'var(--line-2)'),
                        color: c?.ink ?? 'var(--ink)',
                      }}
                    >
                      {selfie ? null : initials(p.name).slice(0, 1)}
                    </span>
                  )
                })}
                {people.length > FACES && <span className="face more">+{people.length - FACES}</span>}
              </span>
            )}
            {badges.map((b) => (
              <span key={b} className="daycard-pill">
                {b}
              </span>
            ))}
          </div>
        )}
      </div>
      {day.built && (
        <Link className="daycard-watch" to={`/d/${day.id}/play`} aria-label={`Watch ${day.name}`}>
          <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
            <path d="M3 1.8v8.4L10 6z" fill="currentColor" />
          </svg>
          Watch
        </Link>
      )}
    </li>
  )
}
