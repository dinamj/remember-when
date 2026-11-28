import { Link } from 'react-router-dom'
import { supabaseMode } from '../session.ts'

/** Shown when a /d/<id> link points at a day the API doesn't know. With logins (Supabase backend) that also means a
 *  day the caller isn't in and an invite link without, or with an old, token: the API answers all of them alike. */
export default function DayMissing() {
  const invite = supabaseMode()
  return (
    <div className="placeholder">
      <div className="card">
        <div className="eyebrow">{invite ? "Can't open this day" : 'Not found'}</div>
        <h1>{invite ? "This invite link isn't valid any more" : "This day doesn't exist"}</h1>
        <p className="muted">
          {invite
            ? 'Ask the host for a new one. If you joined this day before, open it on the phone or browser you joined with.'
            : 'The link may be mistyped, or the day was made on another computer.'}
        </p>
        <div>
          <Link className="btn primary" to="/">
            Create a day
          </Link>
        </div>
      </div>
    </div>
  )
}
