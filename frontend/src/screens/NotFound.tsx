import { Link } from 'react-router-dom'

export default function NotFound() {
  return (
    <div className="placeholder">
      <div className="card">
        <div className="eyebrow">Not found</div>
        <h1>Nothing here</h1>
        <p className="muted">This page doesn't exist.</p>
        <div>
          <Link className="btn primary" to="/">
            Back to the start
          </Link>
        </div>
      </div>
    </div>
  )
}
