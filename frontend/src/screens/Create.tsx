import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { createDay } from '../api.ts'
import PreviewDiorama from '../components/PreviewDiorama.tsx'
import { setHost } from '../me.ts'
import { supabaseMode } from '../session.ts'

/** 1 Create (host): name and date of the day. */
export default function Create() {
  const navigate = useNavigate()
  const [name, setName] = useState('Big Saturday')
  const [date, setDate] = useState('2026-07-18')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function onCreate(e: FormEvent) {
    e.preventDefault()
    if (!name.trim() || !date || busy) return
    setBusy(true)
    setError(null)
    try {
      const day = await createDay(name.trim(), date)
      if (!supabaseMode()) setHost(day.id)   // Supabase: the login that created it is the host
      navigate(`/d/${day.id}/join`)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setBusy(false)
    }
  }

  return (
    <div className="wrap">
      <div className="hero-grid">
        <PreviewDiorama className="hero-art">
          <div className="quote">
            <div className="eyebrow">Narrator</div>
            <div style={{ fontSize: 16, lineHeight: 1.45 }}>“Everyone took photos. Nobody looked at them again. Until now.”</div>
          </div>
        </PreviewDiorama>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <form className="card form" onSubmit={onCreate}>
            <div className="eyebrow">New day</div>
            <h1>Relive a day you spent together</h1>
            <p className="muted" style={{ margin: 0, lineHeight: 1.55 }}>
              Everyone adds their photos. Remember When finds who was where, rebuilds the places in 3D and tells the story of your day, with a narrator who has opinions.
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
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ flexShrink: 0, marginTop: 1 }}>
                <path d="M12 3l2.5 5 5.5.8-4 3.9.9 5.5L12 15.6 7.1 18.2l.9-5.5-4-3.9 5.5-.8z" />
              </svg>
              <span>
                You are the host. Friends join with a link and add their photos. When everyone is done, you press <b>Build our day</b>.
              </span>
            </div>
            {error && <div className="error" role="alert">{error}</div>}
            <div className="form-actions">
              <button className="btn primary big" type="submit" disabled={!name.trim() || !date || busy}>
                {busy ? 'Creating…' : 'Create day and invite friends'}
              </button>
            </div>
          </form>
        </div>
      </div>
    </div>
  )
}
