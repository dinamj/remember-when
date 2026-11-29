import { Link, useLocation } from 'react-router-dom'
import { useAccount } from '../useAccount.ts'
import AccountMenu from './AccountMenu.tsx'
import { notInDemo } from '../demo.ts'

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

const ICON = { width: 18, height: 18, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', strokeWidth: 2, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true } as const

/** The top bar: the logo and name on the left; Create and Your days as a pair and the account on the
 *  right. No steps: each page's main button leads to the next step. On phones Create and Your days are icons only. */
export default function TopBar({ starting = false }: { starting?: boolean }) {
  const { pathname } = useLocation()
  const onCreate = pathname === '/'
  const onDays = pathname === '/days'
  const demo = !!useAccount().account?.demo

  return (
    <header className="topbar">
      <Link className="brand" to="/" aria-label="Remember When, start">
        <BrandMark />
        <Wordmark />
      </Link>
      <span className="spacer" />
      <nav className="topnav" aria-label="Main">
        <Link
          className={`yourdays${onCreate ? ' on' : ''}`}
          to="/"
          aria-label="Create"
          aria-current={onCreate ? 'page' : undefined}
          onClick={(e) => {
            if (!demo) return
            e.preventDefault()   // the demo account makes no days
            notInDemo('Creating a day')
          }}
        >
          <svg {...ICON}>
            <path d="M12 5v14M5 12h14" />
          </svg>
          <span className="yourdays-label">Create</span>
        </Link>
        {/* "Your days": the library of the login's days, its own page */}
        <Link className={`yourdays${onDays ? ' on' : ''}`} to="/days" aria-label="Your days" aria-current={onDays ? 'page' : undefined}>
          <svg {...ICON}>
            <rect x="3.5" y="3.5" width="7" height="7" rx="2" />
            <rect x="13.5" y="3.5" width="7" height="7" rx="2" />
            <rect x="3.5" y="13.5" width="7" height="7" rx="2" />
            <rect x="13.5" y="13.5" width="7" height="7" rx="2" />
          </svg>
          <span className="yourdays-label">Your days</span>
        </Link>
      </nav>
      <AccountMenu starting={starting} />
    </header>
  )
}
