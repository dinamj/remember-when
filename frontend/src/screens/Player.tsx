import { useEffect, useState } from 'react'
import { useParams, useSearchParams } from 'react-router-dom'
import { adaptEpisode, blankMap, loadDayMap, loadEpisode, type EpisodeModel } from '../player/episode.ts'
import PlayerStage from '../player/PlayerStage.tsx'

/** 4 Relive: the episode player at /d/:dayId/play. It plays the day's episode in the day's one genre; a ?genre= from an
 *  old link is ignored.
 *  Dev: ?fixture=1 plays public/dev-fixtures/episodes.json (the Berlin test day) on public/berlin-map.json, without the
 *  API; there &genre= picks one of the fixture's genres. */
export default function Player() {
  const dayId = useParams().dayId ?? ''
  const [params] = useSearchParams()
  const fixture = params.get('fixture') === '1'
  const fixtureGenre = fixture ? params.get('genre') : null
  const [state, setState] = useState<{ key: string; model?: EpisodeModel; error?: string } | null>(null)
  const key = dayId + '|' + fixture + '|' + (fixtureGenre ?? '')

  useEffect(() => {
    let alive = true
    Promise.all([loadEpisode(dayId, fixture, fixtureGenre), loadDayMap(dayId, fixture)])
      .then(([loaded, map]) => { if (alive) setState({ key, model: adaptEpisode(loaded, map ?? blankMap(loaded.ep)) }) })
      .catch((err) => { if (alive) setState({ key, error: err instanceof Error ? err.message : String(err) }) })
    return () => { alive = false }
  }, [dayId, fixture, fixtureGenre, key])

  if (!state || state.key !== key) return <div className="player-msg muted">Loading the episode…</div>
  if (state.error || !state.model) return <div className="player-msg"><div className="error">{state.error}</div></div>
  return <PlayerStage key={state.key} M={state.model} />
}
