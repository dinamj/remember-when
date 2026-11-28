// Dev page /dev/map?src=<url of a map.json>: any map the build's map step made (backend/services/basemap.py), in the
// real player, without a built day. The places are the map's own (`places`, as dioramas from the Berlin test day's
// layouts), the trips straight lines between them in order; no photos, no narration. Default src: the Berlin fixture.
//   /dev/map?src=/api/days/<id>/map      a day's map from the API
//   /dev/map?src=http://localhost:8790/map.json   a map file served from elsewhere (with CORS)
import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { adaptEpisode, type DayMap, type EpisodeFile, type EpisodeModel } from '../player/episode.ts';
import PlayerStage from '../player/PlayerStage.tsx';
import type { SceneLayout } from '../three/sceneKit.ts';
import bakery from './examples/berlin-bakery.json';
import delta from './examples/berlin-delta.json';
import lake from './examples/berlin-lake.json';

const LAYOUTS = [bakery, delta, lake] as unknown as SceneLayout[];
const hhmm = (min: number) => String(Math.floor(min / 60)).padStart(2, '0') + ':' + String(min % 60).padStart(2, '0');

/** A stub episode on the map's places: one an hour from 09:00, an hour long, straight trips between them. */
function stubEpisode(map: DayMap): EpisodeFile {
  const [lng0, lat0] = map.origin, kx = 111320 * Math.cos(lat0 * Math.PI / 180);
  const ll = ([x, z]: [number, number]): [number, number] => [lat0 - z / 111320, lng0 + x / kx];
  const ids = Object.keys(map.places).filter((k) => map.detail[k] || Object.keys(map.detail).length === 0);
  const line = (text: string) => ({ text, seconds: 3 });
  const places = ids.map((id, i) => {
    const [lat, lng] = ll(map.places[id]);
    return { id, site: id, name: id, label: null, area: null, lat, lng, from: hhmm(540 + i * 90), to: hhmm(600 + i * 90), photo_count: 0,
      chapter: { title: id, intro: line(id), stops: [] }, poles: [], scene: LAYOUTS[i % LAYOUTS.length] };
  });
  const travels = places.slice(1).map((b, i) => {
    const a = places[i];
    return { from: a.id, to: b.id, how: 'straight' as const, m: Math.round(Math.hypot((b.lat - a.lat) * 111320, (b.lng - a.lng) * kx)), depart: a.to, arrive: b.from,
      pts: [[a.lat, a.lng], [b.lat, b.lng]] as [number, number][] };
  });
  return { version: 1, day: { title: 'Map check', date: '2026-01-01', genre: 'nature', genre_name: 'Nature', from: places[0]?.from ?? '09:00',
    to: places[places.length - 1]?.to ?? '10:00', narration_seconds: 0 }, people: [], places, travels, photos: [], cold_open: line(''), closing: line('') };
}

export default function DevMap() {
  const src = useSearchParams()[0].get('src') || '/berlin-map.json';
  const [state, setState] = useState<{ src: string; model?: EpisodeModel; error?: string } | null>(null);

  useEffect(() => {
    let alive = true;
    fetch(src)
      .then((r) => { if (!r.ok) throw new Error('Could not load ' + src + ' (' + r.status + ')'); return r.json() as Promise<DayMap>; })
      .then((map) => { if (alive) setState({ src, model: adaptEpisode({ ep: stubEpisode(map), genre: 'nature', genres: ['nature'], dayName: 'Map check', fileBase: null }, map) }); })
      .catch((err) => { if (alive) setState({ src, error: err instanceof Error ? err.message : String(err) }); });
    return () => { alive = false; };
  }, [src]);

  if (!state || state.src !== src) return <div className="player-msg muted">Loading the map…</div>;
  if (state.error || !state.model) return <div className="player-msg"><div className="error">{state.error}</div></div>;
  return <PlayerStage M={state.model} onGenre={() => {}} />;
}
