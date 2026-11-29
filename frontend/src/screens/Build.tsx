import { useCallback, useEffect, useState } from 'react'
import { Link, Navigate, useNavigate, useParams } from 'react-router-dom'
import { getBuild, type BuildJob, type BuildStep, type BuildStepKey } from '../api.ts'
import { cacheBuild, cachedBuild } from '../cache.ts'
import PreviewDiorama from '../components/PreviewDiorama.tsx'
import { BuildSkeleton } from '../components/Skeletons.tsx'
import TravelMap from '../components/TravelMap.tsx'
import { amHost as callerIsHost } from '../me.ts'
import { beginBuild } from '../startBuild.ts'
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

/** 3 Build: the build's live progress. It starts in the Room, after a confirm (no "Ready to build"
 *  screen in between); a day without a build goes back to the Room.
 *  No prices or build counts here, nor anywhere in the UI; the API still refuses
 *  a login's 4th paid build and its message shows where the build was started.
 *  Desktop: an example diorama to play with on the left, the card with the steps on the right. Phone:
 *  the card first, the diorama under it. No narrator lines here; the main action sits at the card's
 *  bottom centre. */
export default function Build() {
  const dayId = useParams().dayId ?? ''
  const navigate = useNavigate()
  const { day, error: dayError, notFound } = useDay(dayId)
  /** undefined while loading; null when the day was never built. Starts with this page load's copy (cache.ts) */
  const [job, setJob] = useState<BuildJob | null | undefined>(() => cachedBuild(dayId))
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const active = !!job && (job.status === 'queued' || job.status === 'running')

  const poll = useCallback(async () => {
    try {
      const j = await getBuild(dayId)
      cacheBuild(dayId, j)
      setJob(j)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }, [dayId])

  // poll while the build runs
  useEffect(() => {
    void poll()
  }, [poll])
  useEffect(() => {
    if (!active) return
    const id = window.setInterval(() => void poll(), POLL_MS)
    return () => window.clearInterval(id)
  }, [poll, active])

  if (notFound) return <DayMissing />
  const loadError = (!day && dayError) || (job === undefined && error)
  if (loadError) return <div className="wrap muted">{loadError}</div>
  // nothing built and nothing running: there is no build to show, the Room is where a build starts
  if (job === null) return <Navigate to={`/d/${dayId}`} replace />
  if (!day || !job) return <BuildSkeleton />

  const amHost = callerIsHost(day)

  /** "Try again" after a failed build: starts it at once (the host just chose to). */
  async function retry() {
    setStarting(true)
    setError(null)
    try {
      setJob(await beginBuild(dayId))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setStarting(false)
    }
  }

  // ---------------------------------------------------------------- the build's progress
  const failed = job.status === 'error'
  const done = job.status === 'done'

  return (
    <section className="build">
      {/* while the build runs, the hand-drawn travel map covers the preview (fades); the preview runs on under it */}
      <PreviewDiorama className="build-stage" minutes={timeOfDay(job)}>
        <TravelMap dayId={dayId} progress={progressOf(job)} show={active} />
      </PreviewDiorama>
      <div className="card">
        <div className="eyebrow">{done ? 'Your day is ready' : failed ? 'The build stopped' : 'Building your day'}</div>
        <h1 style={{ fontSize: 32 }}>{day.name}</h1>
        <ol className="steps">
          {stages(job.steps).map((st) => (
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
            <b>The build failed.</b> {job.error}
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
              <button className="btn primary big" type="button" disabled={starting} onClick={() => void retry()}>
                {starting ? 'Starting…' : 'Try again'}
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
