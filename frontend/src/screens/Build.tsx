import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ApiError, getBuild, getEstimate, startBuild, type BuildJob, type BuildStep, type BuildStepKey, type Estimate, type EstimateStep } from '../api.ts'
import { plural } from '../format.ts'
import { getMe, isHost } from '../me.ts'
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
  awards: () => 'Polishing the trophies. Not everyone will win.',
  export: () => 'Script finished. I am very proud of it.',
}
const DONE_LINE = 'Script finished. I am very proud of it.'
const ERROR_LINE = 'I have lost my place. This is not part of the show.'

const money = (usd: number) => `$${usd.toFixed(2)}`

/** 3 Build: the cost estimate, then the build's live progress per step. */
export default function Build() {
  const dayId = useParams().dayId ?? ''
  const navigate = useNavigate()
  const { day, error: dayError, notFound } = useDay(dayId)
  /** undefined while loading; null when the day was never built */
  const [job, setJob] = useState<BuildJob | null | undefined>(undefined)
  /** a finished build the host chose to build over: show the estimate instead of it */
  const [dismissed, setDismissed] = useState<string | null>(null)
  const [estimate, setEstimate] = useState<Estimate | null>(null)
  const [estimating, setEstimating] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const shown = job && job.id !== dismissed ? job : null
  const active = !!shown && (shown.status === 'queued' || shown.status === 'running')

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

  const loadEstimate = useCallback(async () => {
    setEstimating(true)
    setError(null)
    try {
      setEstimate(await getEstimate(dayId))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setEstimating(false)
    }
  }, [dayId])

  const needEstimate = job !== undefined && !shown
  useEffect(() => {
    if (needEstimate && !estimate && !estimating && !error) void loadEstimate()
  }, [needEstimate, estimate, estimating, error, loadEstimate])

  if (notFound) return <DayMissing />
  if (!day || job === undefined) return <div className="wrap muted">{dayError ?? 'Loading…'}</div>

  const meId = getMe(dayId)
  const amHost = day.host_person ? day.host_person === meId : isHost(dayId)
  const photoCount = day.people.reduce((n, p) => n + p.photo_count, 0)

  async function build(confirmPaid: boolean) {
    setStarting(true)
    setError(null)
    try {
      const j = await startBuild(dayId, confirmPaid)
      setConfirming(false)
      setEstimate(null)
      setDismissed(null)
      setJob(j)
    } catch (err) {
      // 409: the cost changed (confirm again) or someone else started a build
      const detail = err instanceof ApiError ? (err.detail as { estimate?: Estimate; job?: BuildJob } | undefined) : undefined
      if (detail?.estimate) setEstimate(detail.estimate)
      if (detail?.job) {
        setDismissed(null)
        setJob(detail.job)
      }
      setConfirming(false)
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setStarting(false)
    }
  }

  function buildAgain() {
    if (shown) setDismissed(shown.id)
    setEstimate(null)
    setError(null)
  }

  // ---------------------------------------------------------------- the estimate (nothing built yet, or building again)
  if (!shown) {
    const line = estimate
      ? estimate.paid
        ? `Some of this is new to me. Reading it costs about ${money(estimate.total)}.`
        : 'I have seen all of this before. Building it again costs nothing.'
      : NARRATOR.places(photoCount)
    return (
      <section className="build">
        <div className="card">
          <div className="eyebrow">{amHost ? 'Ready to build' : 'Waiting for the host'}</div>
          <h1 style={{ fontSize: 32 }}>{day.name}</h1>
          {!estimate && !error && <div className="muted">{estimating ? 'Counting what is cached…' : 'Loading…'}</div>}
          {estimate && (
            <>
              <ol className="steps">
                {estimate.steps.map((s) => (
                  <li key={s.key} className={s.paid && !s.cached ? 'paid' : undefined}>
                    <span className="ic" />
                    <span>{s.label}</span>
                    <span className="res">{estimateText(s)}</span>
                  </li>
                ))}
              </ol>
              <div className="build-total">
                <span>Total</span>
                <b>{estimate.paid ? `about ${money(estimate.total)}` : `${money(0)}, all cached`}</b>
              </div>
              {estimate.warnings.map((w) => (
                <div className="warnbox" key={w}>
                  {w}
                </div>
              ))}
            </>
          )}
          {error && (
            <div className="error" role="alert">
              {error}
            </div>
          )}
          {amHost ? (
            estimate && (
              <div className="build-actions">
                {confirming ? (
                  <div className="confirm" role="alertdialog" aria-label="Confirm a paid build">
                    <span style={{ flex: 1 }}>This calls Gemini and costs about {money(estimate.total)}. Build?</span>
                    <button className="btn" type="button" onClick={() => setConfirming(false)} disabled={starting}>
                      Cancel
                    </button>
                    <button className="btn primary" type="button" onClick={() => void build(true)} disabled={starting}>
                      Yes, build
                    </button>
                  </div>
                ) : (
                  <button
                    className="btn primary big"
                    type="button"
                    disabled={starting}
                    onClick={() => (estimate.paid ? setConfirming(true) : void build(false))}
                  >
                    {estimate.paid ? `Build for about ${money(estimate.total)}` : 'Build (free, from cache)'}
                  </button>
                )}
                <Link className="btn" to={`/d/${dayId}`}>
                  Back to the room
                </Link>
              </div>
            )
          ) : (
            <div className="build-actions">
              <span className="muted" style={{ fontSize: 13, flex: 1 }}>
                The host starts the build. This page follows along.
              </span>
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

  // ---------------------------------------------------------------- the build's progress
  const running = shown.steps.find((s) => s.status === 'running')
  const failed = shown.status === 'error'
  const done = shown.status === 'done'
  const line = done ? DONE_LINE : failed ? ERROR_LINE : running ? NARRATOR[running.key](photoCount) : shown.status === 'queued' ? 'Getting ready. Notebook open, pen in hand.' : NARRATOR.places(photoCount)
  const spent = money(shown.cost_so_far)

  return (
    <section className="build">
      <div className="card">
        <div className="eyebrow">{done ? 'Your day is ready' : failed ? 'The build stopped' : 'Building your day'}</div>
        <h1 style={{ fontSize: 32 }}>{day.name}</h1>
        <ol className="steps">
          {shown.steps.map((s) => (
            <li key={s.key} className={stepClass(s)}>
              <span className="ic" aria-hidden="true" />
              <span>{s.label}</span>
              <span className="res">{progressText(s)}</span>
            </li>
          ))}
        </ol>
        <div className="build-total">
          <span>{done ? `Built${shown.seconds != null ? ` in ${shown.seconds} s` : ''}` : 'Spent so far'}</span>
          <b>{spent}</b>
        </div>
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
              <button className="btn primary big" type="button" onClick={() => navigate(`/d/${dayId}/play?genre=${shown.genre}`)}>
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

function estimateText(s: EstimateStep): string {
  if (s.key === 'map') return s.cached ? 'cached' : 'free'   // free OpenStreetMap data, cached after the first build
  if (!s.paid) return 'free'
  if (s.cached) return 'cached'
  return `${plural(s.calls, 'call')} · ${money(s.cost)}`
}

function stepClass(s: BuildStep): string | undefined {
  return { pending: undefined, running: 'doing', done: 'done', error: 'error', skipped: 'skipped' }[s.status]
}

function progressText(s: BuildStep): string {
  const parts = [s.detail].filter(Boolean)
  if (s.cost > 0) parts.push(money(s.cost))
  return parts.join(' · ')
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
