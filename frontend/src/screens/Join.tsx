import { useEffect, useMemo, useState, type FormEvent } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { addPerson, ApiError } from '../api.ts'
import { formatDate, joinNames } from '../format.ts'
import { clearMe, getMe, isHost, setMe } from '../me.ts'
import { continueWithGoogle, supabaseMode } from '../session.ts'
import { useAccount } from '../useAccount.ts'
import { useDay, usePalette } from '../useDay.ts'
import DayMissing from './DayMissing.tsx'

const PRONOUNS = ['he/him', 'she/her', 'they/them'] as const
type PronounChoice = (typeof PRONOUNS)[number] | 'other' | 'none' | ''

const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)

/** 1b Join (anyone with the invite link): name, pronouns, colour, selfie, consent. */
export default function Join() {
  const dayId = useParams().dayId ?? ''
  const navigate = useNavigate()
  // the invite token from the link (/d/<id>/join?t=...): the Supabase backend shows and joins the day only with it
  const t = useSearchParams()[0].get('t')
  const { day, error: loadError, notFound } = useDay(dayId, 5000, t)
  const palette = usePalette()
  const supa = supabaseMode()
  const [localMeId, setMeId] = useState(() => (supa ? null : getMe(dayId)))

  const [name, setName] = useState('')
  const [pronounChoice, setPronounChoice] = useState<PronounChoice>('')
  const [ownPronouns, setOwnPronouns] = useState('')
  const [color, setColor] = useState<string | null>(null)
  const [selfie, setSelfie] = useState<File | null>(null)
  const [consent, setConsent] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const anonymous = useAccount().account?.anonymous ?? false
  const [googleError, setGoogleError] = useState<string | null>(null)

  const preview = useMemo(() => (selfie ? URL.createObjectURL(selfie) : null), [selfie])
  useEffect(() => () => void (preview && URL.revokeObjectURL(preview)), [preview])

  const takenBy = useMemo(() => new Map((day?.people ?? []).map((p) => [p.color, p.name])), [day])
  // the first free colour, unless the pick is still free
  const chosen = color && !takenBy.has(color) ? color : (palette.find((c) => !takenBy.has(c.name))?.name ?? null)

  if (notFound) return <DayMissing />
  if (!day) return <div className="wrap muted">{loadError ?? 'Loading…'}</div>

  // Supabase: the API knows who we are from the login; local: this browser remembers it (me.ts)
  const host = supa ? !!day.is_host : isHost(dayId)
  const meId = supa ? day.me : localMeId
  const hostPerson = day.people.find((p) => p.id === day.host_person)
  const me = meId ? day.people.find((p) => p.id === meId) : undefined
  const eyebrow = hostPerson ? `${hostPerson.name} invited you` : host ? 'Your day' : "You're invited"
  const names = day.people.map((p) => p.name)
  const whoIsIn = names.length ? `${joinNames(names)} ${names.length === 1 ? 'is' : 'are'} in` : 'Nobody is in yet'
  const pronouns = pronounChoice === 'other' ? ownPronouns.trim() : pronounChoice === 'none' ? '' : pronounChoice

  async function onJoin(e: FormEvent) {
    e.preventDefault()
    if (busy || !name.trim() || !chosen) return
    setBusy(true)
    setError(null)
    try {
      const person = await addPerson(dayId, { name: name.trim(), pronouns, color: chosen, consent, host, selfie, t })
      if (!supa) setMe(dayId, person.id)
      navigate(`/d/${dayId}`)
    } catch (err) {
      // Supabase: a 404 here means the invite token stopped working since the page loaded
      if (supa && err instanceof ApiError && err.status === 404) setError("This invite link isn't valid any more. Ask the host for a new one.")
      else setError(err instanceof Error ? err.message : String(err))
      setBusy(false)
    }
  }

  function notMe() {
    clearMe(dayId)
    setMeId(null)
  }

  const art = (
    <div className="hero-art" style={{ background: 'linear-gradient(180deg,#eef0f6,#e2e2ee)' }}>
      {/* 3D hero: after the scene kit (step 3) */}
      <div className="quote">
        <div className="eyebrow" style={{ color: '#c9bcf7' }}>Narrator</div>
        <div style={{ fontSize: 16, lineHeight: 1.45 }}>
          “{me ? `${me.name} is back. The narrator pretends not to have noticed.` : `${name.trim() || 'Someone new'} has been invited. The snack table has been warned.`}”
        </div>
      </div>
    </div>
  )

  if (me) {
    return (
      <div className="wrap">
        <div className="hero-grid">
          <div className="card form">
            <div className="eyebrow">{eyebrow}</div>
            <h1>{day.name}</h1>
            <p className="muted" style={{ margin: 0 }}>
              {formatDate(day.date)} · {whoIsIn}
            </p>
            <p style={{ margin: 0, fontSize: 17 }}>
              You're already in as <b>{me.name}</b>.
            </p>
            <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
              <Link className="btn primary big" to={`/d/${dayId}`}>
                Go to the room
              </Link>
              {!supa && (
                <button className="linkbtn" type="button" onClick={notMe}>
                  Not you?
                </button>
              )}
            </div>
          </div>
          {art}
        </div>
      </div>
    )
  }

  return (
    <div className="wrap">
      <div className="hero-grid">
        <form className="card form" onSubmit={onJoin}>
          <div className="eyebrow">{eyebrow}</div>
          <h1>{day.name}</h1>
          <p className="muted" style={{ margin: 0 }}>
            {formatDate(day.date)} · {whoIsIn}
          </p>
          <label className="label" htmlFor="guestName">
            Your name
            <input className="input" id="guestName" value={name} onChange={(e) => setName(e.target.value)} autoComplete="given-name" placeholder="Your name" required />
          </label>

          <fieldset className="fieldset">
            <legend>Pronouns</legend>
            <div className="seg wide" role="group" aria-label="Pronouns">
              {PRONOUNS.map((p) => (
                <button key={p} type="button" aria-pressed={pronounChoice === p} onClick={() => setPronounChoice(p)}>
                  {p}
                </button>
              ))}
              <button type="button" aria-pressed={pronounChoice === 'other'} onClick={() => setPronounChoice('other')}>
                Other
              </button>
              <button type="button" aria-pressed={pronounChoice === 'none'} onClick={() => setPronounChoice('none')}>
                Prefer not to say
              </button>
            </div>
            {pronounChoice === 'other' && (
              <input className="input" aria-label="Your pronouns" value={ownPronouns} onChange={(e) => setOwnPronouns(e.target.value)} autoFocus />
            )}
          </fieldset>

          <fieldset className="fieldset">
            <legend>Your colour</legend>
            <div className="swatches" role="radiogroup" aria-label="Your colour">
              {palette.map((c) => {
                const holder = takenBy.get(c.name)
                const on = c.name === chosen
                return (
                  <button
                    key={c.name}
                    type="button"
                    role="radio"
                    className="swatch"
                    aria-checked={on}
                    aria-label={holder ? `${capital(c.name)}, taken by ${holder}` : capital(c.name)}
                    title={holder ? `Taken by ${holder}` : capital(c.name)}
                    disabled={!!holder}
                    style={{ background: c.hex }}
                    onClick={() => setColor(c.name)}
                  >
                    {on && (
                      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke={c.ink} strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                        <path d="M5 12.5l4.5 4.5L19 7.5" />
                      </svg>
                    )}
                  </button>
                )
              })}
            </div>
          </fieldset>

          <div style={{ display: 'flex', gap: 16, alignItems: 'center' }}>
            <label htmlFor="selfie" className="selfie" aria-label="Add a selfie">
              {preview ? (
                <img src={preview} alt="Your selfie" />
              ) : (
                <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="#4f37b8" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M4 8h3l2-2h6l2 2h3v11H4z" />
                  <circle cx="12" cy="13" r="3.5" />
                </svg>
              )}
            </label>
            <input type="file" id="selfie" accept="image/*" hidden onChange={(e) => setSelfie(e.target.files?.[0] ?? null)} />
            <div>
              <div style={{ fontWeight: 600 }}>{selfie ? 'Selfie added' : 'Add a selfie'}</div>
              <div className="muted" style={{ fontSize: 13, lineHeight: 1.45 }}>
                {selfie && !consent
                  ? "Without face matching, your selfie isn't kept."
                  : 'So the narrator knows which photos you are in. Click the circle.'}
              </div>
            </div>
          </div>
          <label style={{ display: 'flex', gap: 10, alignItems: 'flex-start', fontSize: 13, lineHeight: 1.5 }}>
            <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} style={{ width: 20, height: 20, margin: 0, accentColor: '#7a5ce6', flexShrink: 0 }} />
            I agree that my face is matched in the photos of this day. Only people in this day can see the result.
          </label>
          {error && <div className="error" role="alert">{error}</div>}
          <button className="btn primary big" type="submit" disabled={busy || !name.trim() || !chosen}>
            {busy ? 'Joining…' : 'Join and add my photos'}
          </button>
          {supa && anonymous && (
            // optional: with Google, this day is also on the guest's other phones (and an earlier login's days come along)
            <div className="muted" style={{ fontSize: 13, display: 'flex', alignItems: 'center', gap: 4, flexWrap: 'wrap', marginTop: -8 }}>
              Use the app on more than one phone?
              <button className="linkbtn" type="button" onClick={async () => setGoogleError(await continueWithGoogle())}>
                Continue with Google
              </button>
            </div>
          )}
          {googleError && <div className="error" role="alert">{googleError}</div>}
        </form>
        {art}
      </div>
    </div>
  )
}
