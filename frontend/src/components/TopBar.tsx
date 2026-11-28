import { Link, useLocation } from 'react-router-dom'
import AccountMenu from './AccountMenu.tsx'

const STEPS = [
  { key: 'create', label: 'Create' },
  { key: 'photos', label: 'Photos' },
  { key: 'build', label: 'Build' },
  { key: 'watch', label: 'Watch' },
] as const

type StepKey = (typeof STEPS)[number]['key']

/** Where each step lives inside a day. */
const STEP_PATH: Record<StepKey, string> = { create: '', photos: '', build: '/build', watch: '/play' }

/** Which step crumb a path belongs to (null for pages outside the flow). */
function stepFor(pathname: string): StepKey | null {
  if (pathname === '/') return 'create'
  const m = pathname.match(/^\/d\/[^/]+(\/[^/]*)?\/?$/)
  if (!m) return null
  const sub = m[1] ?? ''
  if (sub === '' || sub === '/' || sub === '/join') return 'photos'
  if (sub === '/build') return 'build'
  if (sub === '/play') return 'watch'
  return null
}

/** The app's mark: the lake diorama with the houses, Mia and Ben (also on the landing page). */
export function BrandMark({ size = 40 }: { size?: number }) {
  return <img className="brandmark" src="/remember-when.svg" width={size} height={size} alt="" />
}

/** The name, set on two staggered lines: "Remember" and, under it to the right, "When". Both in
 *  Fraunces Italic, "Remember" in blue, "When" in orange. */
export function Wordmark() {
  return (
    <span className="wordmark">
      <span className="remember">Remember</span>
      <span className="when">When</span>
    </span>
  )
}

export default function TopBar() {
  const { pathname } = useLocation()
  const current = stepFor(pathname)
  const currentIndex = STEPS.findIndex((s) => s.key === current)
  const dayId = pathname.match(/^\/d\/([^/]+)/)?.[1] ?? null

  return (
    <header className="topbar">
      <Link className="brand" to="/" aria-label="Remember When, start">
        <BrandMark />
        <Wordmark />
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
      {/* "Your days": the library of the login's days, its own page; on phones the icon only */}
      <Link className={`yourdays${pathname === '/days' ? ' on' : ''}`} to="/days" aria-label="Your days" aria-current={pathname === '/days' ? 'page' : undefined}>
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <rect x="3.5" y="3.5" width="7" height="7" rx="2" />
          <rect x="13.5" y="3.5" width="7" height="7" rx="2" />
          <rect x="3.5" y="13.5" width="7" height="7" rx="2" />
          <rect x="13.5" y="13.5" width="7" height="7" rx="2" />
        </svg>
        <span className="yourdays-label">Your days</span>
      </Link>
      <AccountMenu />
    </header>
  )
}
