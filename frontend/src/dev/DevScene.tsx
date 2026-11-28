// Dev page /dev/scene/:place: one place of the Berlin test day as a diorama, to check the scene kit
// (src/three/sceneKit.ts) on its own. place = bakery | delta | lake.
import { useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import type { SceneLayout, Venue } from '../three/sceneKit.ts';
import { SceneView } from '../three/sceneView.ts';
import type { PaletteMode } from '../three/scenePalettes.ts';
import bakery from './examples/berlin-bakery.json';
import delta from './examples/berlin-delta.json';
import lake from './examples/berlin-lake.json';
import './devScene.css';

// The three places of the Berlin test day. Through unknown, because JSON
// imports are typed loosely (number[] instead of [x, z], string instead of 'north' | ...).
const EXAMPLES: Record<string, SceneLayout> = {
  bakery: bakery as unknown as SceneLayout,
  delta: delta as unknown as SceneLayout,
  lake: lake as unknown as SceneLayout,
};
const PLACES_UI: [string, string][] = [['bakery', 'Bakery'], ['delta', 'Delta Campus'], ['lake', 'Lake']];
const MODES_UI: [PaletteMode, string][] = [['clay', 'Clay'], ['natural', 'Natural']];

export default function DevScene() {
  const params = useParams();
  const placeId = params.place && EXAMPLES[params.place] ? params.place : 'bakery';
  const layout = EXAMPLES[placeId];

  const stageRef = useRef<HTMLDivElement>(null);
  const viewRef = useRef<SceneView | null>(null);
  const modeRef = useRef<PaletteMode>('natural');
  const [mode, setMode] = useState<PaletteMode>('natural');
  const [orbit, setOrbit] = useState(true);

  // one SceneView per place; disposed on unmount and before the next place (StrictMode mounts twice)
  useEffect(() => {
    const view = new SceneView(stageRef.current!, layout, { palette: modeRef.current, onOrbitChange: setOrbit });
    viewRef.current = view;
    setOrbit(view.autoOrbit);
    return () => {
      view.dispose();
      if (viewRef.current === view) viewRef.current = null;
    };
  }, [layout]);

  useEffect(() => {
    modeRef.current = mode;
    viewRef.current?.setPaletteMode(mode);
  }, [mode]);

  const venue: Venue = layout.venue && typeof layout.venue === 'object' ? layout.venue : { kind: layout.venue || 'venue', indoor: true, ground: 'floor' };
  const title = layout.name || venue.kind || 'Venue';
  // the names of the planned figures: planPeople makes one plan per person, in layout order
  const names = (layout.people || []).map((p) => p.name).join(', ');
  const note = [layout.name ? venue.kind : null, names || null, 'built from photos, not to scale'].filter(Boolean).join(' · ');

  return (
    <div className="dev-scene" data-palette={mode}>
      <div className="ds-stage" ref={stageRef} />

      <div className="ds-hud">
        <div className="ds-hud-row">
          <div className="ds-hud-text">
            <div className="ds-title">{title[0].toUpperCase() + title.slice(1)}</div>
            <div className="ds-note">{note}</div>
            <nav className="ds-seg ds-places" aria-label="Example place">
              {PLACES_UI.map(([id, label]) => (
                <Link key={id} to={`/dev/scene/${id}`} aria-current={id === placeId ? 'page' : undefined}>{label}</Link>
              ))}
            </nav>
          </div>
          <div className="ds-seg" role="group" aria-label="Color version">
            {MODES_UI.map(([m, label]) => (
              <button key={m} type="button" aria-pressed={mode === m} onClick={() => setMode(m)}>{label}</button>
            ))}
          </div>
        </div>
      </div>

      <div className="ds-foot">
        <div className="ds-hint"><span className="mouse">Drag to rotate &middot; scroll to zoom</span><span className="touch">Drag to rotate &middot; pinch to zoom</span></div>
        <button
          className="ds-orbit"
          type="button"
          aria-pressed={orbit}
          aria-label={orbit ? 'Pause auto-orbit' : 'Resume auto-orbit'}
          title={orbit ? 'Pause auto-orbit' : 'Resume auto-orbit'}
          onClick={() => viewRef.current?.setAutoOrbit(!orbit)}
        >
          <span className="dot" aria-hidden="true" />
          <span className="lbl">Auto-orbit</span>
        </button>
      </div>
    </div>
  );
}
