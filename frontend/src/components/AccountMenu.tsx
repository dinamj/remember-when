import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { initials } from '../format.ts'
import { clearNotice, signedIn, signOut } from '../session.ts'
import { useAccount } from '../useAccount.ts'

/** Top bar, Supabase backend only: the Google account's initials, a card with name, email and "Log out", and once a
 *  notice after coming back from Google. Small on purpose: the app is not about accounts. Signing in happens on the
 *  landing page (screens/Landing.tsx). */
const AVATAR_KEY = 'rw.avatar'

/** starting: the app is still loading the login (App.tsx). The avatar shown last time stands in, so the buttons
 *  beside it don't move when it comes (no layout shift). */
export default function AccountMenu({ starting = false }: { starting?: boolean }) {
  const { account, notice } = useAccount()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const box = useRef<HTMLDivElement>(null)

  // a notice after coming back from Google opens the card once, so it's seen
  const shown = open || !!notice

  const close = useCallback(() => {
    setOpen(false)
    setError(null)
    clearNotice()
  }, [])

  useEffect(() => {
    if (!shown) return
    const onDown = (e: PointerEvent) => box.current && !box.current.contains(e.target as Node) && close()
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && close()
    document.addEventListener('pointerdown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [shown, close])

  if (!account || !signedIn(account)) {
    const last = starting ? readAvatar() : null
    return last ? <div className="acct" aria-hidden="true"><span className="acct-avatar">{last}</span></div> : null
  }

  async function onSignOut() {
    setBusy(true)
    setError(null)
    const err = await signOut()   // the landing page follows: the app shows it without a Google session
    setBusy(false)
    if (err) return setError(err)
    setOpen(false)
    navigate('/')   // signing in again (Google or the demo) starts at Home, not at the day that was open
  }

  const label = account.demo ? 'Demo' : (account.name ?? account.email ?? 'Google account')
  saveAvatar(initials(label) || 'G')
  return (
    <div className="acct" ref={box}>
      <button className="acct-avatar" type="button" aria-expanded={shown} aria-label={`Signed in as ${label}`} title={label} onClick={() => (shown ? close() : setOpen(true))}>
        {initials(label) || 'G'}
      </button>
      {shown && (
        <div className="acct-card card" role="dialog" aria-label="Your account">
          {notice && <p className="acct-notice">{notice}</p>}
          {account.demo ? (
            <p>
              <b>Demo</b>
              <br />
              <span className="muted">A shared account to try the app. Log out to sign in with Google.</span>
            </p>
          ) : (
            <p>
              {account.name && <b>{account.name}</b>}
              {account.name && account.email && <br />}
              {account.email && <span className="muted">{account.email}</span>}
            </p>
          )}
          <button className="btn" type="button" onClick={onSignOut} disabled={busy}>
            {busy ? 'Logging out…' : 'Log out'}
          </button>
          {error && <div className="error" role="alert">{error}</div>}
        </div>
      )}
    </div>
  )
}

function readAvatar(): string | null {
  try {
    return localStorage.getItem(AVATAR_KEY)
  } catch {
    return null
  }
}

function saveAvatar(text: string) {
  try {
    if (localStorage.getItem(AVATAR_KEY) !== text) localStorage.setItem(AVATAR_KEY, text)
  } catch {
    /* private mode */
  }
}
