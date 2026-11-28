import { useEffect, useState } from 'react'
import { useParams, useSearchParams } from 'react-router-dom'
import { adaptEpisode, blankMap, loadDayMap, loadEpisode, type EpisodeModel } from '../player/episode.ts'
import PlayerStage from '../player/PlayerStage.tsx'

/** 4 Relive: the episode player at /d/:dayId/play?genre=.
 *  Dev: ?fixture=1 plays public/dev-fixtures/episodes.json (the Berlin test day) on public/berlin-map.json, without the API. */
export default function Player() {
  const dayId = useParams().dayId ?? ''
  const [params, setParams] = useSearchParams()
  const genre = params.get('genre')
  const fixture = params.get('fixture') === '1'
  const [state, setState] = useState<{ key: string; model?: EpisodeModel; error?: string } | null>(null)
  const key = dayId + '|' + (genre ?? '') + '|' + fixture

  useEffect(() => {
    let alive = true
    Promise.all([loadEpisode(dayId, genre, fixture), loadDayMap(dayId, fixture)])
      .then(([loaded, map]) => { if (alive) setState({ key, model: adaptEpisode(loaded, map ?? blankMap(loaded.ep)) }) })
      .catch((err) => { if (alive) setState({ key, error: err instanceof Error ? err.message : String(err) }) })
    return () => { alive = false }
  }, [dayId, genre, fixture, key])

  // switching the narrator style loads that genre's episode (the stops, and so the photos on the poles, differ)
  const onGenre = (g: string) => {
    const next = new URLSearchParams(params)
    next.set('genre', g)
    setParams(next)
  }

  if (!state || state.key !== key) return <div className="player-msg muted">Loading the episode…</div>
  if (state.error || !state.model) return <div className="player-msg"><div className="error">{state.error}</div></div>
  return <PlayerStage key={state.model.genre} M={state.model} onGenre={onGenre} />
}
