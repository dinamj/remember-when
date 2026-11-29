import { useEffect, useRef, useSyncExternalStore } from 'react'
import { useNavigate } from 'react-router-dom'
import { closeNotInDemo as close, notInDemoState, subscribeNotInDemo } from '../demo.ts'
import { signOut } from '../session.ts'

/** The demo account (backend/demo.py) can open and watch its one day, nothing else. New day, Build
 *  again, uploads, the narrator pick and the day menu stay visible; clicking one opens this dialog instead, in the
 *  style of the build confirmation (opened with demo.ts notInDemo). The API refuses those calls for the demo account
 *  anyway. Mounted once in App.tsx, for the demo account only. */
export default function NotInDemo() {
  const what = useSyncExternalStore(subscribeNotInDemo, notInDemoState)
  const navigate = useNavigate()
  const ok = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (!what) return
    ok.current?.focus()
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && close()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [what])

  if (!what) return null

  async function ownDay() {
    close()
    if (!(await signOut())) navigate('/')   // the landing page, with Continue with Google
  }

  return (
    <div className="confirm-overlay" role="dialog" aria-modal="true" aria-labelledby="notInDemoTitle" onPointerDown={(e) => e.target === e.currentTarget && close()}>
      <div className="card panel delete-card">
        <h2 id="notInDemoTitle">Not part of the demo</h2>
        <p>
          {what} isn't part of the demo. Here you can open the demo day, look through everyone's photos and watch the episode. To make your own day, log out and sign in with Google.
        </p>
        <div className="delete-actions">
          <button className="btn" type="button" onClick={() => void ownDay()}>
            Log out
          </button>
          <button className="btn primary" type="button" ref={ok} onClick={close}>
            Got it
          </button>
        </div>
      </div>
    </div>
  )
}
