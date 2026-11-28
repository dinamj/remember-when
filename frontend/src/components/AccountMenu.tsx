import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { initials } from '../format.ts'
import { clearNotice, continueWithGoogle, signOutToAnonymous } from '../session.ts'
import { useAccount } from '../useAccount.ts'

/** Top bar, Supabase backend only: "Keep my days" for an anonymous login (link Google), or the Google account with
 *  "Sign out". Small on purpose: the app is not about accounts. */
export default function AccountMenu() {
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

  if (!account) return null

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

  async function onSignOut() {
    setBusy(true)
    setError(null)
    const err = await signOutToAnonymous()
    setBusy(false)
    if (err) return setError(err)
    setOpen(false)
    navigate('/')
  }

  const label = account.name ?? account.email ?? 'Google account'
  return (
    <div className="acct" ref={box}>
      {account.anonymous ? (
        <button className="acct-btn" type="button" aria-expanded={shown} onClick={() => (shown ? close() : setOpen(true))}>
          Keep <span className="long">my </span>days
        </button>
      ) : (
        <button className="acct-avatar" type="button" aria-expanded={shown} aria-label={`Signed in as ${label}`} title={label} onClick={() => (shown ? close() : setOpen(true))}>
          {initials(label) || 'G'}
        </button>
      )}
      {shown && (
        <div className="acct-card card" role="dialog" aria-label={account.anonymous ? 'Keep my days' : 'Your account'}>
          {notice && <p className="acct-notice">{notice}</p>}
          {account.anonymous ? (
            <>
              <p>Sign in with Google to find your days on another phone.</p>
              <button className="btn primary" type="button" onClick={onGoogle} disabled={busy}>
                {busy ? 'Opening Google…' : 'Continue with Google'}
              </button>
            </>
          ) : (
            <>
              <p>
                {account.name && <b>{account.name}</b>}
                {account.name && account.email && <br />}
                {account.email && <span className="muted">{account.email}</span>}
              </p>
              <button className="btn" type="button" onClick={onSignOut} disabled={busy}>
                {busy ? 'Signing out…' : 'Sign out'}
              </button>
            </>
          )}
          {error && <div className="error" role="alert">{error}</div>}
        </div>
      )}
    </div>
  )
}
