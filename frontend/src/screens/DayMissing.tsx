import { Link } from 'react-router-dom'

/** Shown when a /d/<id> link points at a day the API doesn't know. */
export default function DayMissing() {
  return (
    <div className="placeholder">
      <div className="card">
        <div className="eyebrow">Not found</div>
        <h1>This day doesn't exist</h1>
        <p className="muted">The link may be mistyped, or the day was made on another computer.</p>
        <div>
          <Link className="btn primary" to="/">
            Create a day
          </Link>
        </div>
      </div>
    </div>
  )
}
