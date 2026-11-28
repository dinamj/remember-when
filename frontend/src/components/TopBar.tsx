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

/** Where each step lives inside a day. */
const STEP_PATH: Record<StepKey, string> = { create: '', photos: '', build: '/build', relive: '/play' }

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
  const dayId = pathname.match(/^\/d\/([^/]+)/)?.[1] ?? null
  const badge = BADGE[useApiHealth()]

  return (
    <header className="topbar">
      <Link className="brand" to="/" aria-label="Lore, start">
        <LoreMark />
        Lore <small>working name</small>
      </Link>
      <nav className="crumbs" aria-label="Steps">
        {STEPS.map((s, i) => {
          const cls = currentIndex >= 0 && i < currentIndex ? 'crumb done' : 'crumb'
          const step = i === currentIndex ? 'step' : undefined
          // Inside a day the steps are links: from the player back to the Room (people, photos, build)
          const to = s.key === 'create' ? '/' : dayId ? `/d/${dayId}${STEP_PATH[s.key]}` : null
          return to && i !== currentIndex ? (
            <Link key={s.key} className={cls} to={to}>
              {i + 1} {s.label}
            </Link>
          ) : (
            <span key={s.key} className={cls} aria-current={step}>
              {i + 1} {s.label}
            </span>
          )
        })}
      </nav>
      {dayId && current !== 'photos' && (
        // phones hide the steps: one link back to the day's Room instead
        <Link className="dayback" to={`/d/${dayId}`}>
          ← Day
        </Link>
      )}
      <span className="spacer" />
      <span className={`health ${badge.cls}`} role="status" title="Checks /api/health every 10 s">
        {badge.text}
      </span>
      <AccountMenu />
    </header>
  )
}
