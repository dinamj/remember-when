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

export default function App() {
  return (
    <div className="app">
      <TopBar />
      <main className="main screen">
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
      </main>
    </div>
  )
}
