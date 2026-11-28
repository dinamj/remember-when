import { useCallback, useEffect, useState } from 'react'
import { Route, Routes } from 'react-router-dom'
import './App.css'
import TopBar from './components/TopBar.tsx'
import Build from './screens/Build.tsx'
import Create from './screens/Create.tsx'
import DevMap from './dev/DevMap.tsx'
import DevScene from './dev/DevScene.tsx'
import Join from './screens/Join.tsx'
import NotFound from './screens/NotFound.tsx'
import Player from './screens/Player.tsx'
import Room from './screens/Room.tsx'
import { startSession } from './session.ts'

/** The backend's config and, on Supabase, the anonymous login, before any screen calls the API. */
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

export default function App() {
  const start = useStart()
  return (
    <div className="app">
      <TopBar />
      <main className="main screen">
        {start.ready ? (
          <Routes>
            <Route path="/" element={<Create />} />
            <Route path="/d/:dayId" element={<Room />} />
            <Route path="/d/:dayId/join" element={<Join />} />
            <Route path="/d/:dayId/build" element={<Build />} />
            <Route path="/d/:dayId/play" element={<Player />} />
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
          <div className="wrap muted">Loading…</div>
        )}
      </main>
    </div>
  )
}
