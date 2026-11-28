// Stand-alone entry for the dev scene page, without the app shell: http://localhost:5173/dev-scene.html#bakery
// (or #delta, #lake). Renders DevScene full-window in a MemoryRouter, keeping the place in the URL hash, so it can
// be checked at any window size. In the app, the route is
// /dev/scene/:place under the top bar.
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import '../index.css';
import DevScene from './DevScene.tsx';
import HashSync from './HashSync.tsx';

const place = location.hash.slice(1) || 'bakery';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <MemoryRouter initialEntries={['/dev/scene/' + place]}>
      <HashSync />
      <div style={{ position: 'fixed', inset: 0 }}>
        <Routes>
          <Route path="/dev/scene/:place" element={<DevScene />} />
        </Routes>
      </div>
    </MemoryRouter>
  </StrictMode>,
);
