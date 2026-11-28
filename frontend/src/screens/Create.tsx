import { useEffect, useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { createDay, importBerlin, listMyDays, type MyDay } from '../api.ts'
import { formatDate } from '../format.ts'
import { isHost, setHost, setMe } from '../me.ts'
import { supabaseMode } from '../session.ts'
import { useAccount } from '../useAccount.ts'

/** "Your days": the days this login hosts or joined (Supabase), every day on this computer (local). Nothing when
 *  there are none, or when the list can't be loaded (it's a shortcut, the links still work). */
function YourDays() {
  const userId = useAccount().account?.userId
  const [days, setDays] = useState<MyDay[] | null>(null)
  useEffect(() => {
    if (supabaseMode() && !userId) return   // signed out: the landing page replaces this screen
    let alive = true
    listMyDays()
      .then((d) => alive && setDays(d))
      .catch(() => alive && setDays(null))
    return () => {
      alive = false
    }
  }, [userId])   // again after signing in or out: another login, other days
  if (!days?.length) return null
  return (
    <section className="card mydays" aria-labelledby="yourDays">
      <h2 id="yourDays">Your days</h2>
      <ul>
        {days.map((d) => {
          const host = d.is_host ?? isHost(d.id)
          return (
            <li key={d.id}>
              <Link className="day-name" to={`/d/${d.id}`}>
                {d.name}
              </Link>
              <span className="when">
                {formatDate(d.date)}
                {host ? ' · host' : supabaseMode() ? ' · guest' : ''}
              </span>
              {d.built && (
                <Link className="watch" to={`/d/${d.id}/play`}>
                  Watch
                </Link>
              )}
            </li>
          )
        })}
      </ul>
    </section>
  )
}

/** 1 Create (host): name and date of the day. */
export default function Create() {
  const navigate = useNavigate()
  const [name, setName] = useState('Big Saturday')
  const [date, setDate] = useState('2026-07-18')
  const [busy, setBusy] = useState<'create' | 'import' | null>(null)
  const [error, setError] = useState<string | null>(null)

  async function onCreate(e: FormEvent) {
    e.preventDefault()
    if (!name.trim() || !date || busy) return
    setBusy('create')
    setError(null)
    try {
      const day = await createDay(name.trim(), date)
      if (!supabaseMode()) setHost(day.id)   // Supabase: the login that created it is the host
      navigate(`/d/${day.id}/join`)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setBusy(null)
    }
  }

  async function onImport() {
    if (busy) return
    setBusy('import')
    setError(null)
    try {
      const day = await importBerlin()
      if (!supabaseMode()) {
        setHost(day.id)
        setMe(day.id, day.host_person ?? 'mia')
      }
      navigate(`/d/${day.id}`, { state: day.warning ? { warning: day.warning } : undefined })
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setBusy(null)
    }
  }

  return (
    <div className="wrap">
      <div className="hero-grid">
        <div className="hero-art">
          {/* 3D hero: after the scene kit (step 3) */}
          <div className="quote">
            <div className="eyebrow" style={{ color: '#c9bcf7' }}>Narrator</div>
            <div style={{ fontSize: 16, lineHeight: 1.45 }}>“Everyone took photos. Nobody looked at them again. Until now.”</div>
          </div>
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <YourDays />
          <form className="card form" onSubmit={onCreate}>
            <div className="eyebrow">New day</div>
            <h1>Relive a day you spent together</h1>
            <p className="muted" style={{ margin: 0, lineHeight: 1.55 }}>
              Everyone adds their photos. Lore finds who was where, rebuilds the places in 3D and tells the story of your day, with a narrator who has opinions.
            </p>
            <label className="label" htmlFor="dayName">
              Name of the day
              <input className="input" id="dayName" value={name} onChange={(e) => setName(e.target.value)} autoComplete="off" required />
            </label>
            <label className="label" htmlFor="dayDate">
              Date
              <input className="input" id="dayDate" type="date" value={date} onChange={(e) => setDate(e.target.value)} required />
            </label>
            <div className="hostnote">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#4f37b8" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ flexShrink: 0, marginTop: 1 }}>
                <path d="M12 3l2.5 5 5.5.8-4 3.9.9 5.5L12 15.6 7.1 18.2l.9-5.5-4-3.9 5.5-.8z" />
              </svg>
              <span>
                You are the host. Friends join with a link and add their photos. When everyone is done, you press <b>Build our day</b>.
              </span>
            </div>
            {error && <div className="error" role="alert">{error}</div>}
            <div style={{ display: 'flex', gap: 12, alignItems: 'center', marginTop: 4 }}>
              <button className="btn primary big" type="submit" disabled={!name.trim() || !date || busy !== null}>
                {busy === 'create' ? 'Creating…' : 'Create day and invite friends'}
              </button>
            </div>
          </form>
          <div className="muted" style={{ fontSize: 13, display: 'flex', alignItems: 'center', gap: 4, justifyContent: 'flex-end', flexWrap: 'wrap' }}>
            Testing?
            <button className="linkbtn" type="button" onClick={onImport} disabled={busy !== null}>
              {busy === 'import' ? 'Importing…' : 'Import the Berlin test day'}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
