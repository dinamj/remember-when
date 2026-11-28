import type { ReactNode } from 'react'

/** A centered card that stands in for a screen until its step fills it in. */
export default function Placeholder({ eyebrow, title, children }: { eyebrow: string; title: string; children: ReactNode }) {
  return (
    <div className="placeholder">
      <div className="card">
        <div className="eyebrow">{eyebrow}</div>
        <h1>{title}</h1>
        <p className="muted">{children}</p>
      </div>
    </div>
  )
}
