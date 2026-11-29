import { useCallback, useEffect, useState } from 'react'
import { Navigate, Route, Routes, useLocation, useParams } from 'react-router-dom'
import './App.css'
import { RouteSkeleton } from './components/Skeletons.tsx'
import NotInDemo from './components/NotInDemo.tsx'
import TopBar from './components/TopBar.tsx'
import Build from './screens/Build.tsx'
import Create from './screens/Create.tsx'
import Days from './screens/Days.tsx'
import DevMap from './dev/DevMap.tsx'
import DevScene from './dev/DevScene.tsx'
import Join from './screens/Join.tsx'
import Landing from './screens/Landing.tsx'
import NotFound from './screens/NotFound.tsx'
import Player from './screens/Player.tsx'
import Room from './screens/Room.tsx'
import { signedIn, startSession, supabaseMode } from './session.ts'
import { useAccount } from './useAccount.ts'

/** The backend's config and, on Supabase, the stored login (and a return from Google), before any screen calls the API. */
function useStart(): { ready: boolean; error: string | null; retry: () => void } {
  const [state, setState] = useState<{ ready: boolean; error: string | null }>({ ready: false, error: null })
  const run = useCallback(() => {
    setState({ ready: false, error: null })
    startSession()
      .then(() => setState({ ready: true, error: null }))
      .catch((err) => setState({ ready: false, error: err instanceof Error ? err.message : String(err) }))
  }, [])
  useEffect(run, [run])
  return { ...state, retry: run }
}

/** A day's screen, started afresh for each day: going from one day straight to another (same route, new :dayId) never
 *  shows the first day's data under the second day's URL. */
function PerDay({ screen: Screen }: { screen: () => React.ReactNode }) {
  return <Screen key={useParams().dayId} />
}

export default function App() {
  const start = useStart()
  const { account } = useAccount()
  const { pathname } = useLocation()
  // Supabase: sign-in comes first, on every URL; an old anonymous session counts as signed out (session.ts). The dev
  // pages stay open (suggestion, Claude): they call no API, and the local stack has no Google to sign in with.
  if (start.ready && supabaseMode() && !signedIn(account) && !pathname.startsWith('/dev/')) return <Landing />
  return (
    <div className="app">
      <TopBar starting={!start.ready} />
      <main className="main screen">
        {start.ready ? (
          <Routes>
            {/* the demo account makes no days: its start page is Your days, with the demo day */}
            <Route path="/" element={account?.demo ? <Navigate to="/days" replace /> : <Create />} />
            <Route path="/days" element={<Days />} />
            <Route path="/d/:dayId" element={<PerDay screen={Room} />} />
            <Route path="/d/:dayId/join" element={<PerDay screen={Join} />} />
            <Route path="/d/:dayId/build" element={<PerDay screen={Build} />} />
            <Route path="/d/:dayId/play" element={<PerDay screen={Player} />} />
            <Route path="/dev/scene/:place" element={<DevScene />} />
            <Route path="/dev/map" element={<DevMap />} />
            <Route path="*" element={<NotFound />} />
          </Routes>
        ) : start.error ? (
          <div className="placeholder">
            <div className="card" role="alert">
              <div className="eyebrow">Can't start</div>
              <h1>Something is offline</h1>
              <p className="muted">{start.error}</p>
              <div>
                <button className="btn primary" type="button" onClick={start.retry}>
                  Try again
                </button>
              </div>
            </div>
          </div>
        ) : (
          <RouteSkeleton />
        )}
      </main>
      {account?.demo && <NotInDemo />}
    </div>
  )
}
