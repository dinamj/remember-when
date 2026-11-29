import { useCallback, useEffect, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { ApiError, estimateBuild, getBuild, startBuild, type BuildEstimate, type BuildJob, type BuildStep, type BuildStepKey, type Genre } from '../api.ts'
import { cacheBuild, cachedBuild, fetchGenres, savedGenres } from '../cache.ts'
import PreviewDiorama from '../components/PreviewDiorama.tsx'
import { BuildSkeleton } from '../components/Skeletons.tsx'
import TravelMap from '../components/TravelMap.tsx'
import { plural } from '../format.ts'
import { amHost as callerIsHost } from '../me.ts'
import { useDay } from '../useDay.ts'
import DayMissing from './DayMissing.tsx'

const POLL_MS = 1000

/** The preview's time of day follows the build: morning before it starts, dusk when it is done, in
 *  between by the share of the build that is done. Visual only. */
const MORNING = 10 * 60
const DUSK = 21.5 * 60   // half an hour after the player's sunset (player/util.ts sunAt): the first blue of dusk
/** Rough share of the build's time per step, so the sun moves about evenly while it runs: the photo descriptions,
 *  the places and the script take longest. Other steps count 1. */
const STEP_WEIGHT: Partial<Record<BuildStepKey, number>> = { describe: 3, venue: 3, script: 2, export: 0.5 }

/** 0 before the build, 1 when done: finished steps count whole, the running one half. */
function progressOf(job: BuildJob | null): number {
  if (!job || job.status === 'queued') return 0
  if (job.status === 'done') return 1
  let total = 0
  let done = 0
  for (const s of job.steps) {
    const w = STEP_WEIGHT[s.key] ?? 1
    total += w
    if (s.status === 'done' || s.status === 'skipped') done += w
    else if (s.status === 'running') done += w / 2
  }
  return total > 0 ? done / total : 0
}

const timeOfDay = (job: BuildJob | null) => MORNING + progressOf(job) * (DUSK - MORNING)

/** 3 Build: start the build of the day's genre, then its live progress per step.
 *  No prices here, nor anywhere in the UI: the server log prints each build's estimate.
 *  Desktop: an example diorama to play with on the left, the card with the steps on the right. Phone:
 *  the card first, the diorama under it. No narrator lines here; the main action sits at the card's
 *  bottom centre.
 *  Paid builds per login: before the build the host sees how many of their 3 are left and whether this
 *  one uses one (a build with nothing new doesn't); with none left, the button is off and the API's message shows. */
export default function Build() {
  const dayId = useParams().dayId ?? ''
  const navigate = useNavigate()
  const { day, error: dayError, notFound } = useDay(dayId)
  /** undefined while loading; null when the day was never built. Starts with this page load's copy (cache.ts) */
  const [job, setJob] = useState<BuildJob | null | undefined>(() => cachedBuild(dayId))
  /** a finished build the host chose to build over: show the start card instead of it */
  const [dismissed, setDismissed] = useState<string | null>(null)
  const [genres, setGenres] = useState<Genre[]>(savedGenres)
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  /** the host's estimate before a build: does it use a paid build, how many are left */
  const [est, setEst] = useState<BuildEstimate | null>(null)
  const [estFailed, setEstFailed] = useState(false)
  /** opened from the Room's "Build again": the start card, not the last finished build. Applied once,
   *  when the build first loads; a build started from here then shows as usual */
  const again = !!(useLocation().state as { again?: boolean } | null)?.again
  const [againApplied, setAgainApplied] = useState(false)
  if (again && !againApplied && job !== undefined) {
    setAgainApplied(true)
    if (job && (job.status === 'done' || job.status === 'error')) setDismissed(job.id)
  }

  const shown = job && job.id !== dismissed ? job : null
  const active = !!shown && (shown.status === 'queued' || shown.status === 'running')
  const photoTotal = day ? day.people.reduce((n, p) => n + p.photo_count, 0) : 0
  const wantsEstimate = !!day && callerIsHost(day) && job !== undefined && !shown && photoTotal > 0

  useEffect(() => {
    if (!wantsEstimate) return
    let live = true
    // only for the note on builds left; without it the button still works and the API still enforces the limit
    estimateBuild(dayId).then((e) => live && setEst(e)).catch(() => live && setEstFailed(true))
    return () => {
      live = false
    }
  }, [dayId, wantsEstimate, photoTotal])

  useEffect(() => {
    fetchGenres().then(setGenres).catch(() => {})
  }, [])

  const poll = useCallback(async () => {
    try {
      const j = await getBuild(dayId)
      cacheBuild(dayId, j)
      setJob(j)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }, [dayId])

  // poll while nothing is shown yet (a guest waits for the host) or while the build runs
  useEffect(() => {
    void poll()
  }, [poll])
  const keepPolling = job !== undefined && (!shown || active)
  useEffect(() => {
    if (!keepPolling) return
    const id = window.setInterval(() => void poll(), POLL_MS)
    return () => window.clearInterval(id)
  }, [poll, keepPolling])

  if (notFound) return <DayMissing />
  const loadError = (!day && dayError) || (job === undefined && error)
  if (loadError) return <div className="wrap muted">{loadError}</div>
  // a built day opens on its finished build (the diorama and the stages); a new day, or "Build again", on the start card
  if (!day || job === undefined) return <BuildSkeleton built={!again && (day ? day.built : true)} />

  const amHost = callerIsHost(day)
  const photoCount = photoTotal
  const genre = genres.find((g) => g.id === day.genre)
  const noBuildsLeft = !!est?.paid && est.builds_left === 0

  async function build() {
    setStarting(true)
    setError(null)
    try {
      const j = await startBuild(dayId)
      setDismissed(null)
      setJob(j)
    } catch (err) {
      // 409: someone else started a build: follow that one. 429: this login used its paid builds
      const detail = err instanceof ApiError ? (err.detail as { job?: BuildJob; code?: string } | undefined) : undefined
      if (detail?.code === 'build_limit') setEst((e) => (e ? { ...e, paid: true, builds_left: 0 } : e))
      if (detail?.job) {
        setDismissed(null)
        setJob(detail.job)
      }
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setStarting(false)
    }
  }

  function buildAgain() {
    if (shown) setDismissed(shown.id)
    setError(null)
  }

  // ---------------------------------------------------------------- before the build (nothing built yet, or building again)
  if (!shown) {
    return (
      <section className="build">
        {/* before the build: the same loop through the day as on Create */}
        <div className="card">
          <div className="eyebrow">{amHost ? 'Ready to build' : 'Waiting for the host'}</div>
          <h1 style={{ fontSize: 32 }}>{day.name}</h1>
          <div className="muted">
            {plural(photoCount, 'photo')}
            {genre && (
              <>
                {' · Narrator: '}
                <b style={{ color: 'var(--ink)' }}>{genre.title}</b>
              </>
            )}
          </div>
          {amHost && est && est.builds_left !== null && !noBuildsLeft && (
            <div className="muted">{allowance(est.paid, est.builds_left, est.build_limit)}</div>
          )}
          {/* while the estimate loads: the usual sentence in grey, so the card doesn't grow when it comes */}
          {wantsEstimate && !est && !estFailed && (
            <div className="muted" aria-hidden="true"><span className="sk-ghost">{allowance(true, 3, 3)}</span></div>
          )}
          {error ? (
            <div className="error" role="alert">
              {error}
            </div>
          ) : noBuildsLeft && est ? (
            <div className="error" role="alert">
              You've used all {est.build_limit} builds this account gets. Days you already built still play, and
              building again with nothing new still works.
            </div>
          ) : null}
          <div className="build-actions">
            {amHost ? (
              <button className="btn primary big" type="button" disabled={starting || photoCount === 0 || noBuildsLeft} onClick={() => void build()}>
                {starting ? 'Starting…' : 'Build our day'}
              </button>
            ) : (
              <span className="muted waiting">The host starts the build. This page follows along.</span>
            )}
            <div className="more">
              <Link className="btn" to={`/d/${dayId}`}>
                Back to the room
              </Link>
            </div>
          </div>
        </div>
      </section>
    )
  }

  // ---------------------------------------------------------------- the build's progress
  const failed = shown.status === 'error'
  const done = shown.status === 'done'

  return (
    <section className="build">
      {/* while the build runs, the hand-drawn travel map covers the preview (fades); the preview runs on under it */}
      <PreviewDiorama className="build-stage" minutes={timeOfDay(shown)}>
        <TravelMap dayId={dayId} progress={progressOf(shown)} show={active} />
      </PreviewDiorama>
      <div className="card">
        <div className="eyebrow">{done ? 'Your day is ready' : failed ? 'The build stopped' : 'Building your day'}</div>
        <h1 style={{ fontSize: 32 }}>{day.name}</h1>
        <ol className="steps">
          {stages(shown.steps).map((st) => (
            <li key={st.label} className={stepClass(st)}>
              <span className="ic" aria-hidden="true" />
              <span className="txt">
                <span className="name">{st.label}</span>
              </span>
            </li>
          ))}
        </ol>
        {failed && (
          <div className="error" role="alert">
            <b>The build failed.</b> {shown.error}
          </div>
        )}
        {error && !failed && (
          <div className="error" role="alert">
            {error}
          </div>
        )}
        {(done || failed) && (
          <div className="build-actions">
            {done && (
              <button className="btn primary big" type="button" onClick={() => navigate(`/d/${dayId}/play`)}>
                Watch the episode
              </button>
            )}
            {failed && amHost && (
              <button className="btn primary big" type="button" onClick={buildAgain}>
                Try again
              </button>
            )}
            <div className="more">
              <Link className="btn" to={`/d/${dayId}`}>
                Back to the room
              </Link>
            </div>
          </div>
        )}
      </div>
    </section>
  )
}

/** The note on the host's paid builds (no prices: those stay in the server log). */
function allowance(paid: boolean, left: number, limit: number): string {
  if (!paid) return `Nothing new since the last build, so this one doesn't count toward your ${limit} builds.`
  return `${left} of ${limit} builds left on this account. This build uses one.`
}

function stepClass(s: { status: BuildStep['status'] }): string | undefined {
  return { pending: undefined, running: 'doing', done: 'done', error: 'error', skipped: 'done' }[s.status]
}

/** What the user sees of the build (the pipeline's 11 steps and their details are for developers):
 *  four stages in the pipeline's order, each done, running or waiting. The API still reports every step. */
const STAGES: { label: string; keys: BuildStepKey[] }[] = [
  { label: 'Finding where you went', keys: ['places', 'names', 'route', 'map'] },
  { label: 'Looking at your photos', keys: ['sortout', 'faces', 'describe'] },
  { label: 'Rebuilding the places', keys: ['venue'] },
  { label: 'Writing the story', keys: ['facts', 'script', 'awards', 'export'] },
]

function stages(steps: BuildStep[]): { label: string; status: BuildStep['status'] }[] {
  return STAGES.map(({ label, keys }) => {
    const mine = steps.filter((s) => keys.includes(s.key))
    const st = mine.map((s) => s.status)
    const finished = (x: BuildStep['status']) => x === 'done' || x === 'skipped'
    const status: BuildStep['status'] = st.includes('error') ? 'error'
      : mine.length > 0 && st.every(finished) ? 'done'
      : st.includes('running') || (st.some(finished) && st.includes('pending')) ? 'running'
      : 'pending'
    return { label, status }
  })
}
