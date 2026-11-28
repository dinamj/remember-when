import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ApiError, getBuild, getGenres, startBuild, type BuildJob, type BuildStep, type BuildStepKey, type Genre } from '../api.ts'
import { plural } from '../format.ts'
import lake from '../dev/examples/berlin-lake.json'
import { amHost as callerIsHost } from '../me.ts'
import type { SceneLayout } from '../three/sceneKit.ts'
import { SceneView } from '../three/sceneView.ts'
import { useDay } from '../useDay.ts'
import DayMissing from './DayMissing.tsx'

const POLL_MS = 1000

/** What the narrator says while a step runs. */
const NARRATOR: Record<BuildStepKey, (photos: number) => string> = {
  places: (n) => `Please wait. I am reading ${plural(n, 'photo')} and forming opinions.`,
  names: () => 'Looking up where you were. The map knows things.',
  route: () => 'Tracing your steps. Every single one of them.',
  map: () => 'Drawing the map. Every street, every pond, every bench.',
  sortout: () => 'Some of these are blurry. I will be kind about it.',
  faces: () => 'Matching faces to selfies. Everyone looks like themselves, mostly.',
  describe: () => 'Reading every photo closely. Someone is always eating.',
  venue: () => 'Building chairs. So many chairs.',
  script: () => 'I have found a running gag. I will not let it go.',
  awards: () => 'Polishing the trophies. Almost everyone gets one.',
  export: () => 'Script finished. I am very proud of it.',
}
const DONE_LINE = 'Script finished. I am very proud of it.'
const ERROR_LINE = 'I have lost my place. This is not part of the show.'

/** 3 Build: start the build of the day's genre, then its live progress per step.
 *  No prices here, nor anywhere in the UI: the server log prints each build's estimate.
 *  Desktop: an example diorama to play with on the left, the card with the steps on the right. Phone:
 *  the card first, the diorama under it. */
export default function Build() {
  const dayId = useParams().dayId ?? ''
  const navigate = useNavigate()
  const { day, error: dayError, notFound } = useDay(dayId)
  /** undefined while loading; null when the day was never built */
  const [job, setJob] = useState<BuildJob | null | undefined>(undefined)
  /** a finished build the host chose to build over: show the start card instead of it */
  const [dismissed, setDismissed] = useState<string | null>(null)
  const [genres, setGenres] = useState<Genre[]>([])
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const shown = job && job.id !== dismissed ? job : null
  const active = !!shown && (shown.status === 'queued' || shown.status === 'running')

  useEffect(() => {
    getGenres().then(setGenres).catch(() => {})
  }, [])

  const poll = useCallback(async () => {
    try {
      setJob(await getBuild(dayId))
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
  if (!day || job === undefined) return <div className="wrap muted">{dayError ?? 'Loading…'}</div>

  const amHost = callerIsHost(day)
  const photoCount = day.people.reduce((n, p) => n + p.photo_count, 0)
  const genre = genres.find((g) => g.id === day.genre)

  async function build() {
    setStarting(true)
    setError(null)
    try {
      const j = await startBuild(dayId)
      setDismissed(null)
      setJob(j)
    } catch (err) {
      // 409: someone else started a build: follow that one
      const detail = err instanceof ApiError ? (err.detail as { job?: BuildJob } | undefined) : undefined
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
        <ExampleDiorama />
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
          {error && (
            <div className="error" role="alert">
              {error}
            </div>
          )}
          <div className="build-actions">
            {amHost ? (
              <button className="btn primary big" type="button" disabled={starting || photoCount === 0} onClick={() => void build()}>
                {starting ? 'Starting…' : 'Build our day'}
              </button>
            ) : (
              <span className="muted" style={{ fontSize: 13, flex: 1 }}>
                The host starts the build. This page follows along.
              </span>
            )}
            <Link className="btn" to={`/d/${dayId}`}>
              Back to the room
            </Link>
          </div>
          <Narrator line={NARRATOR.places(photoCount)} />
        </div>
      </section>
    )
  }

  // ---------------------------------------------------------------- the build's progress
  const running = shown.steps.find((s) => s.status === 'running')
  const failed = shown.status === 'error'
  const done = shown.status === 'done'
  const line = done ? DONE_LINE : failed ? ERROR_LINE : running ? NARRATOR[running.key](photoCount) : shown.status === 'queued' ? 'Getting ready. Notebook open, pen in hand.' : NARRATOR.places(photoCount)

  return (
    <section className="build">
      <ExampleDiorama />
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
        {done && shown.seconds != null && (
          <div className="build-total">
            <span>Built in</span>
            <b>{shown.seconds} s</b>
          </div>
        )}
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
              <button className="btn primary" type="button" onClick={buildAgain}>
                Try again
              </button>
            )}
            {done && amHost && (
              <button className="btn" type="button" onClick={buildAgain}>
                Build again
              </button>
            )}
            <Link className="btn" to={`/d/${dayId}`}>
              Back to the room
            </Link>
          </div>
        )}
        <Narrator line={line} />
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
  { label: 'Writing the story', keys: ['script', 'awards', 'export'] },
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

/** The lake of the Berlin test day (the grill by the water, as on the landing page) to turn and zoom while the build
 *  runs. Without its photo markers; the name tags are hidden in CSS. Light like the landing page's: pixel ratio at most
 *  1.5, shadows drawn once, paused while hidden or off screen (SceneView). */
const EXAMPLE: SceneLayout = { ...(lake as unknown as SceneLayout), photos: [] }

function ExampleDiorama() {
  const stage = useRef<HTMLDivElement>(null)

  // one view per mount, freed on unmount (StrictMode mounts twice)
  useEffect(() => {
    const view = new SceneView(stage.current!, EXAMPLE, { lite: true, lateDay: true })
    // touches: a vertical swipe still scrolls the page (phones), a sideways drag turns, two fingers zoom
    const canvas = stage.current!.querySelector('canvas')
    if (canvas) canvas.style.touchAction = 'pan-y'
    return () => view.dispose()
  }, [])

  return (
    <div className="build-stage" ref={stage}>
    </div>
  )
}

function Narrator({ line }: { line: string }) {
  return (
    <div className="teaser" style={{ marginTop: 4 }}>
      <div>
        <div className="who">Narrator</div>
        <div aria-live="polite">“{line}”</div>
      </div>
    </div>
  )
}
