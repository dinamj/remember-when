import { useEffect, useState } from 'react'
import { useParams, useSearchParams } from 'react-router-dom'
import { ApiError } from '../api.ts'
import { adaptEpisode, blankMap, loadDayMap, loadEpisode, refreshPhotoUrls, type EpisodeModel } from '../player/episode.ts'
import { PlayerSkeleton } from '../components/Skeletons.tsx'
import PlayerStage from '../player/PlayerStage.tsx'
import { supabaseMode } from '../session.ts'
import DayMissing from './DayMissing.tsx'

/** Supabase backend: signed photo URLs last an hour, so an open player fetches fresh ones after this long. */
const REFRESH_URLS_MS = 45 * 60 * 1000

/** 4 Watch: the episode player at /d/:dayId/play. It plays the day's episode in the day's one genre; a ?genre= from an
 *  old link is ignored.
 *  Dev: ?fixture=1 plays public/dev-fixtures/episodes.json (the Berlin test day) on public/berlin-map.json, without the
 *  API; there &genre= picks one of the fixture's genres. */
export default function Player() {
  const dayId = useParams().dayId ?? ''
  const [params] = useSearchParams()
  const fixture = params.get('fixture') === '1'
  const fixtureGenre = fixture ? params.get('genre') : null
  const [state, setState] = useState<{ key: string; model?: EpisodeModel; error?: string; missing?: boolean } | null>(null)
  const key = dayId + '|' + fixture + '|' + (fixtureGenre ?? '')

  useEffect(() => {
    let alive = true
    Promise.all([loadEpisode(dayId, fixture, fixtureGenre), loadDayMap(dayId, fixture)])
      .then(([loaded, map]) => { if (alive) setState({ key, model: adaptEpisode(loaded, map ?? blankMap(loaded.ep)) }) })
      .catch((err) => {
        if (alive) setState({ key, error: err instanceof Error ? err.message : String(err), missing: err instanceof ApiError && err.status === 404 })
      })
    return () => { alive = false }
  }, [dayId, fixture, fixtureGenre, key])

  // fresh signed URLs for the photos that load later (a place's poles load when the player gets there)
  const model = state?.key === key ? state.model : undefined
  useEffect(() => {
    if (!model || fixture || !supabaseMode()) return
    let at = Date.now()
    const id = window.setInterval(() => {
      if (Date.now() - at < REFRESH_URLS_MS) return
      at = Date.now()
      refreshPhotoUrls(model, dayId).catch(() => { at = 0 })   // failed: try again on the next tick
    }, 60_000)
    return () => window.clearInterval(id)
  }, [model, dayId, fixture])

  if (!state || state.key !== key) return <PlayerSkeleton />
  if (state.missing) return <DayMissing />
  if (state.error || !state.model) return <div className="player-msg"><div className="error">{state.error}</div></div>
  return <PlayerStage key={state.key} M={state.model} />
}
