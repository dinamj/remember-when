import { useEffect, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { health } from '../api.ts'
import AccountMenu from './AccountMenu.tsx'

const STEPS = [
  { key: 'create', label: 'Create' },
  { key: 'photos', label: 'Photos' },
  { key: 'build', label: 'Build' },
  { key: 'relive', label: 'Relive' },
] as const

type StepKey = (typeof STEPS)[number]['key']

/** Which step crumb a path belongs to (null for pages outside the flow). */
function stepFor(pathname: string): StepKey | null {
  if (pathname === '/') return 'create'
  const m = pathname.match(/^\/d\/[^/]+(\/[^/]*)?\/?$/)
  if (!m) return null
  const sub = m[1] ?? ''
  if (sub === '' || sub === '/' || sub === '/join') return 'photos'
  if (sub === '/build') return 'build'
  if (sub === '/play') return 'relive'
  return null
}

type Status = 'checking' | 'ok' | 'db' | 'offline'

function useApiHealth(intervalMs = 10_000): Status {
  const [status, setStatus] = useState<Status>('checking')
  useEffect(() => {
    let alive = true
    const check = () =>
      health()
        .then((h) => alive && setStatus(h.ok && h.db === 'ok' ? 'ok' : 'db'))
        .catch(() => alive && setStatus('offline'))
    check()
    const id = window.setInterval(check, intervalMs)
    return () => {
      alive = false
      window.clearInterval(id)
    }
  }, [intervalMs])
  return status
}

const BADGE: Record<Status, { cls: string; text: string }> = {
  checking: { cls: '', text: 'API …' },
  ok: { cls: 'ok', text: 'API ok' },
  db: { cls: 'bad', text: 'API db error' },
  offline: { cls: 'bad', text: 'API offline' },
}

/** The app's mark: a little plinth with a flag (also on the landing page). */
export function LoreMark() {
  return (
    <svg width="30" height="30" viewBox="0 0 30 30" aria-hidden="true">
      <rect x="3" y="12" width="24" height="12" rx="4" fill="#b9d39a" />
      <rect x="3" y="19" width="24" height="5" rx="2.5" fill="#c9ad85" />
      <rect x="18" y="4" width="2" height="12" fill="#7a5ce6" />
      <rect x="14" y="3" width="10" height="7" rx="1.5" fill="#7a5ce6" />
    </svg>
  )
}

export default function TopBar() {
  const { pathname } = useLocation()
  const current = stepFor(pathname)
  const currentIndex = STEPS.findIndex((s) => s.key === current)
  const badge = BADGE[useApiHealth()]

  return (
    <header className="topbar">
      <Link className="brand" to="/" aria-label="Lore, start">
        <LoreMark />
        Lore <small>working name</small>
      </Link>
      <nav className="crumbs" aria-label="Steps">
        {STEPS.map((s, i) => (
          <span
            key={s.key}
            className={currentIndex >= 0 && i < currentIndex ? 'crumb done' : 'crumb'}
            aria-current={i === currentIndex ? 'step' : undefined}
          >
            {i + 1} {s.label}
          </span>
        ))}
      </nav>
      <span className="spacer" />
      <span className={`health ${badge.cls}`} role="status" title="Checks /api/health every 10 s">
        {badge.text}
      </span>
      <AccountMenu />
    </header>
  )
}
