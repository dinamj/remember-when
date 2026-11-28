// The landing page (Supabase backend): what every URL shows without a Google session, invite links included. Sign-in
// comes first. Left (on a phone: on top) a live example diorama, the lake of the Berlin test day with
// the group, turning slowly under a narrator line; right the app's name, what it does and "Continue with Google".
// Google brings the browser back to this same URL, so a join link (?t=) carries on as before. session.ts does the rest.
import { useEffect, useRef, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { BrandMark, Wordmark } from '../components/TopBar.tsx'
import lake from '../dev/examples/berlin-lake.json'
import { clearNotice, continueAsTestUser, continueWithGoogle, testLoginOffered } from '../session.ts'
import type { SceneLayout } from '../three/sceneKit.ts'
import { SceneView } from '../three/sceneView.ts'
import { useAccount } from '../useAccount.ts'
import './landing.css'

// What the four of them do in the lake layout, as the nature narrator would put it (Ben is always eating).
const LINES = [
  'Jonas has taken the grill. Nobody else will be allowed near it today.',
  'Ben is eating. Ben has been eating since the bakery.',
  'Lea has the camping chair, and with it the best view of the lake.',
  'Mia heads for the picnic table. She knows where the shade is.',
]
const LINE_MS = 6500

/** Why this URL needs a sign-in, when it's more than the app's front door. */
function reasonFor(pathname: string): string | null {
  if (/^\/d\/[^/]+\/join\/?$/.test(pathname)) return 'Sign in to join the day you were invited to.'
  if (/^\/d\/[^/]+/.test(pathname)) return 'Sign in to open this day.'
  return null
}

function Diorama() {
  const stage = useRef<HTMLDivElement>(null)
  const [line, setLine] = useState(0)

  // one view per mount, freed on unmount (StrictMode mounts twice)
  useEffect(() => {
    const view = new SceneView(stage.current!, lake as unknown as SceneLayout, { ambient: true })
    return () => view.dispose()
  }, [])

  // a new line every few seconds; with reduced motion the first one stays
  useEffect(() => {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const id = window.setInterval(() => !document.hidden && setLine((i) => (i + 1) % LINES.length), LINE_MS)
    return () => window.clearInterval(id)
  }, [])

  return (
    <div className="landing-stage" ref={stage}>
      <p className="landing-caption">Example: Schlachtensee, rebuilt from a group's photos</p>
      <div className="landing-sub" aria-hidden="true">
        <span className="who">Narrator</span>
        <span className="line" key={line}>
          {LINES[line]}
        </span>
      </div>
    </div>
  )
}

/** Google's "G", as on its own sign-in buttons. */
function GoogleG() {
  return (
    <svg width="20" height="20" viewBox="0 0 48 48" aria-hidden="true">
      <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
      <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
      <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
    </svg>
  )
}

export default function Landing() {
  const { pathname } = useLocation()
  const { notice } = useAccount()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const reason = reasonFor(pathname)
  const testLogin = testLoginOffered()

  async function onGoogle() {
    setBusy(true)
    setError(null)
    clearNotice()
    const err = await continueWithGoogle()   // on success the browser leaves for Google
    if (err) {
      setError(err)
      setBusy(false)
    }
  }

  // the team's test login (TEST_LOGIN=1 on the server only): signed in, the app replaces this page on the same URL
  async function onTestUser(user: 1 | 2) {
    setBusy(true)
    setError(null)
    clearNotice()
    const err = await continueAsTestUser(user)
    if (err) setError(err)
    setBusy(false)
  }

  return (
    <div className="landing">
      <div className="landing-brand">
        <BrandMark size={52} />
        <Wordmark />
      </div>
      <Diorama />
      <main className="landing-main">
        <h1>Your group's day, told back by a narrator.</h1>
        <p className="landing-lede">
          Everyone adds their photos of the day. Remember When pools them, rebuilds the places you went and plays the day back as a short episode, with a narrator who has opinions.
        </p>
        <div className="landing-signin">
          {reason && <p className="landing-reason">{reason}</p>}
          <button className="btn big landing-google" type="button" onClick={onGoogle} disabled={busy}>
            <GoogleG />
            {busy ? 'Opening Google…' : 'Continue with Google'}
          </button>
          {testLogin && (
            <div className="landing-test">
              <button className="btn big" type="button" onClick={() => onTestUser(1)} disabled={busy}>
                Continue as Ben (test user)
              </button>
              <button className="linkbtn" type="button" onClick={() => onTestUser(2)} disabled={busy}>
                or as Mia (test user 2)
              </button>
              <span className="muted">Shared accounts for the team, on this dev server only.</span>
            </div>
          )}
          {notice && (
            <p className="landing-notice" role="status">
              {notice}
            </p>
          )}
          {error && (
            <div className="error" role="alert">
              {error}
            </div>
          )}
        </div>
      </main>
      <p className="landing-foot muted">Only the people in a day see its photos.</p>
    </div>
  )
}
