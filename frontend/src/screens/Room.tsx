import { useCallback, useEffect, useRef, useState, type DragEvent } from 'react'
import { Navigate, useNavigate, useParams } from 'react-router-dom'
import { deleteDay, getPhotos, removePerson, steadyUrl, updateDay, uploadPhotos, type Day, type Genre, type GenreId, type Person, type Photo, type Upload } from '../api.ts'
import { cachePhotos, cachedPhotos, fetchGenres, rememberRoomShape, roomShape, savedGenres, type RoomShape } from '../cache.ts'
import InviteCard from '../components/InviteCard.tsx'
import { GenresSkeleton, MissingWarning, RoomSkeleton, SkText, ThumbsSkeleton } from '../components/Skeletons.tsx'
import { clock, formatDate, initials, plural } from '../format.ts'
import { amHost as callerIsHost, clearMe, getMe, myPerson } from '../me.ts'
import { supabaseMode } from '../session.ts'
import { beginBuild } from '../startBuild.ts'
import { useDay, usePalette } from '../useDay.ts'
import DayMissing from './DayMissing.tsx'

const POLL_MS = 5000
// Photos per upload request, so the progress moves. Also at most CHUNK_BYTES per request: phone photos are 5–15 MB,
// and over slow Wi-Fi a big request could run into the dev server's 5 min limit for receiving one request.
const CHUNK = 8
const CHUNK_BYTES = 24 * 1024 * 1024

/** The files in upload order, split into requests of at most CHUNK files and CHUNK_BYTES (a bigger file goes alone). */
function chunks(files: File[]): File[][] {
  const out: File[][] = []
  let cur: File[] = [], bytes = 0
  for (const f of files) {
    if (cur.length && (cur.length >= CHUNK || bytes + f.size > CHUNK_BYTES)) {
      out.push(cur)
      cur = []
      bytes = 0
    }
    cur.push(f)
    bytes += f.size
  }
  if (cur.length) out.push(cur)
  return out
}

/** 2 Room: invite, who's in, my photos, the narrator style and the build button. */
export default function Room() {
  const dayId = useParams().dayId ?? ''
  const navigate = useNavigate()
  const supa = supabaseMode()
  const { day, error, notFound, reload, setDay } = useDay(dayId, POLL_MS)
  const palette = usePalette()
  const [genres, setGenres] = useState<Genre[]>(savedGenres)
  const [removing, setRemoving] = useState<string | null>(null)   // the person whose "Remove" the host opened
  const [confirmBuild, setConfirmBuild] = useState(false)

  useEffect(() => {
    fetchGenres().then(setGenres).catch(() => {})
  }, [])

  // the Room's shape for its skeleton next time (cache.ts): nothing moves when the day comes in
  useEffect(() => {
    const shape = day && shapeOf(day)
    if (shape) rememberRoomShape(dayId, shape)
  }, [day, dayId])

  // local: this browser hasn't joined the day; Supabase: the API says who we are, once the day has loaded
  if (!supa && !getMe(dayId)) return <Navigate to={`/d/${dayId}/join`} replace />
  if (notFound) return <DayMissing />
  if (!day) return error ? <div className="wrap muted">{error}</div> : <RoomSkeleton />
  const meId = myPerson(day)
  const me = meId ? day.people.find((p) => p.id === meId) : undefined
  if (!me) return <Navigate to={`/d/${dayId}/join`} replace />

  const amHost = callerIsHost(day)
  const total = day.people.reduce((n, p) => n + p.photo_count, 0)
  const colorOf = (name: string) => palette.find((c) => c.name === name)
  const watchable = day.has_episode
  // one narrator per episode: the host picks it until the first build, then it is fixed
  const pickable = amHost && !day.built
  const chosen = genres.find((g) => g.id === day.genre)

  function notMe() {
    clearMe(dayId)
    navigate(`/d/${dayId}/join`)
  }

  function left() {
    clearMe(dayId)
    navigate('/')
  }

  async function pickGenre(id: GenreId) {
    if (!pickable || !day || id === day.genre) return
    setDay({ ...day, genre: id })
    try {
      setDay(await updateDay(dayId, { genre: id }))
    } catch {
      void reload()
    }
  }

  return (
    <div className="wrap" style={{ paddingBottom: 0 }}>
      <div className="room-head">
        <div>
          <h1>{day.name}</h1>
          <div className="muted">
            {formatDate(day.date)} · {plural(day.people.length, 'person', 'people')} · {plural(total, 'photo')}
          </div>
          <div className="whoami muted">
            You are <b style={{ color: 'var(--ink)' }}>{me.name}</b>
            {!supa && (
              <>
                {' ·'}
                <button className="linkbtn" type="button" onClick={notMe}>
                  Not you?
                </button>
              </>
            )}
          </div>
        </div>
        <div className="muted" style={{ fontSize: 13, maxWidth: 380, lineHeight: 1.5 }}>
          {hostNote(day, amHost)}
        </div>
      </div>
      <div className="room-grid">
        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          {/* Supabase: only the host has the invite token, so only the host can invite */}
          {(!supa || day.invite_token) && <InviteCard dayId={dayId} token={day.invite_token} />}
          <div className="card panel">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
              <h2>Who's in</h2>
              <span className="muted" style={{ fontSize: 13 }}>
                {plural(total, 'photo')}
              </span>
            </div>
            <div className="people">
              {day.people.map((p) => {
                const c = colorOf(p.color)
                const selfie = steadyUrl(`${dayId}/selfie/${p.id}`, p.selfie_url)
                // the host removes anyone but their own person (they delete the day instead)
                const removable = amHost && p.id !== day.host_person && p.id !== me.id
                return (
                  <div className={removable ? 'person removable' : 'person'} key={p.id}>
                    <span
                      className="avatar"
                      style={{
                        background: selfie ? `center / cover no-repeat url("${selfie}"), ${c?.hex ?? 'var(--line-2)'}` : (c?.hex ?? 'var(--line-2)'),
                        color: c?.ink ?? 'var(--ink)',
                        boxShadow: selfie ? `0 0 0 2px ${c?.hex ?? 'var(--line-2)'}` : undefined,
                      }}
                      aria-label={selfie ? `${p.name}'s selfie` : undefined}
                      role={selfie ? 'img' : undefined}
                    >
                      {selfie ? null : initials(p.name)}
                    </span>
                    <div>
                      <div className="name">
                        {p.name}
                        {p.id === day.host_person && <span className="tag"> host</span>}
                        {p.id === me.id && <span className="tag"> (you)</span>}
                      </div>
                      <div className="status">{[p.pronouns, p.has_selfie ? 'selfie added' : 'no selfie'].filter(Boolean).join(' · ')}</div>
                    </div>
                    <span className="count" title={plural(p.photo_count, 'photo')}>
                      {p.photo_count}
                    </span>
                    {removable && removing !== p.id && (
                      <button className="linkbtn danger" type="button" onClick={() => setRemoving(p.id)} aria-label={`Remove ${p.name}`}>
                        Remove
                      </button>
                    )}
                    {removable && removing === p.id && (
                      <RemovePerson
                        day={day}
                        person={p}
                        leaving={false}
                        onCancel={() => setRemoving(null)}
                        onRemoved={() => {
                          setRemoving(null)
                          void reload()
                        }}
                      />
                    )}
                  </div>
                )
              })}
            </div>
          </div>
          <Teaser day={day} />
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          <MyPhotos dayId={dayId} me={me} onUploaded={reload} />
          <div className="card panel">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', flexWrap: 'wrap', gap: 8 }}>
              <h2>Narrator</h2>
              <span className="muted" style={{ fontSize: 13 }}>
                {pickable ? 'Pick how the day is told. It stays once the day is built.' : day.built ? 'Chosen for this episode' : 'The host picks the narrator'}
              </span>
            </div>
            {genres.length === 0 ? (
              <GenresSkeleton one={!pickable} />
            ) : pickable ? (
              <div className="genres" role="radiogroup" aria-label="How the narrator tells the day">
                {genres.map((g) => (
                  <button key={g.id} type="button" className="genre" role="radio" aria-checked={g.id === day.genre} onClick={() => pickGenre(g.id)}>
                    <b>{g.title}</b>
                    <span>{g.blurb}</span>
                  </button>
                ))}
              </div>
            ) : (
              chosen && (
                <div className="genre chosen">
                  <b>{chosen.title}</b>
                  <span>{chosen.blurb}</span>
                </div>
              )
            )}
          </div>
        </div>
      </div>
      <div className="buildbar">
        {amHost ? (
          <>
            {/* built: watching is the main action, building again (paid) the quieter one */}
            <button className={watchable ? 'btn big' : 'btn primary big'} type="button" onClick={() => setConfirmBuild(true)} disabled={total === 0}>
              {day.built ? 'Build again' : 'Build our day'}
            </button>
            {watchable && (
              <button className="btn primary big" type="button" onClick={() => navigate(`/d/${dayId}/play`)}>
                Watch
              </button>
            )}
          </>
        ) : (
          <>
            <span className="muted buildnote">
              {guestNote(day)}
            </span>
            {watchable && (
              <button className="btn primary big" type="button" onClick={() => navigate(`/d/${dayId}/play`)}>
                Watch
              </button>
            )}
          </>
        )}
      </div>
      {confirmBuild && <BuildConfirm day={day} photos={total} onClose={() => setConfirmBuild(false)} onStarted={() => navigate(`/d/${dayId}/build`)} />}
      {amHost && <DeleteDay day={day} onDeleted={() => navigate('/')} />}
      {!amHost && me.id !== day.host_person && <LeaveDay day={day} me={me} onLeft={left} />}
    </div>
  )
}

/** The host's quiet "Delete day" at the bottom of the Room. It deletes everything of the day for everyone, so it asks
 *  for the day's name typed in first (suggestion, Claude: a second click is too easy on a phone for a step that can't
 *  be undone and takes other people's photos with it). */
/** The host's "Build our day" / "Build again" asks once before it starts (a build takes minutes and
 *  can cost a paid build, but needs no screen of its own). Confirming starts it and opens the progress; a refusal from
 *  the API (e.g. no paid builds left) shows here. */
function BuildConfirm({ day, photos, onClose, onStarted }: { day: Day; photos: number; onClose: () => void; onStarted: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const go = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    go.current?.focus()
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  async function start() {
    setBusy(true)
    setError(null)
    try {
      await beginBuild(day.id)
      onStarted()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setBusy(false)
    }
  }

  return (
    <div className="confirm-overlay" onPointerDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="card panel delete-card" role="dialog" aria-modal="true" aria-labelledby="buildConfirmTitle">
        <h2 id="buildConfirmTitle">{day.built ? 'Build the day again?' : 'Build your day now?'}</h2>
        <p>
          {day.built
            ? `The narrator tells the day again from all ${plural(photos, 'photo')}. The new episode replaces the one you have now.`
            : `The narrator gets everyone's ${plural(photos, 'photo')} and tells the day. Photos added later need another build.`}
        </p>
        {error && <div className="error" role="alert">{error}</div>}
        <div className="delete-actions">
          <button className="btn" type="button" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button className="btn primary" type="button" ref={go} onClick={() => void start()} disabled={busy}>
            {busy ? 'Starting…' : day.built ? 'Build again' : 'Build our day'}
          </button>
        </div>
      </div>
    </div>
  )
}

function DeleteDay({ day, onDeleted }: { day: Day; onDeleted: () => void }) {
  const [open, setOpen] = useState(false)
  const [typed, setTyped] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const matches = typed.trim() === day.name.trim()

  function close() {
    setOpen(false)
    setTyped('')
    setError(null)
  }

  async function onDelete() {
    if (!matches || busy) return
    setBusy(true)
    setError(null)
    try {
      await deleteDay(day.id)
      onDeleted()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setBusy(false)
    }
  }

  if (!open)
    return (
      <div className="room-delete">
        <button className="linkbtn danger" type="button" onClick={() => setOpen(true)}>
          Delete day
        </button>
      </div>
    )
  return (
    <div className="room-delete">
      <form
        className="card panel delete-card"
        onSubmit={(e) => {
          e.preventDefault()
          void onDelete()
        }}
      >
        <h2>Delete “{day.name}”?</h2>
        <p>This deletes the day for everyone: everyone's photos and selfies, and the episode. It can't be undone.</p>
        <label className="label" htmlFor="deleteName">
          Type the day's name to confirm
          <input className="input" id="deleteName" value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" autoFocus placeholder={day.name} />
        </label>
        {error && (
          <div className="error" role="alert">
            {error}
          </div>
        )}
        <div className="delete-actions">
          <button className="btn" type="button" onClick={close} disabled={busy}>
            Cancel
          </button>
          <button className="btn danger" type="submit" disabled={!matches || busy}>
            {busy ? 'Deleting…' : 'Delete day'}
          </button>
        </div>
      </form>
    </div>
  )
}

/** A guest's quiet "Leave this day" at the bottom of the Room, opened like the host's "Delete day". */
function LeaveDay({ day, me, onLeft }: { day: Day; me: Person; onLeft: () => void }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="room-delete">
      {open ? (
        <RemovePerson day={day} person={me} leaving onCancel={() => setOpen(false)} onRemoved={onLeft} />
      ) : (
        <button className="linkbtn danger" type="button" onClick={() => setOpen(true)}>
          Leave this day
        </button>
      )}
    </div>
  )
}

/** Confirms removing someone (the host, from "Who's in") or leaving the day (a guest, for themselves). It can't be
 *  undone, so it says what goes. A second click is enough here (suggestion, Claude): unlike "Delete day" it only takes
 *  one person's photos, and the host or the guest themselves asked for it. */
function RemovePerson({ day, person, leaving, onCancel, onRemoved }: { day: Day; person: Person; leaving: boolean; onCancel: () => void; onRemoved: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const theirs = [person.photo_count ? plural(person.photo_count, 'photo') : null, person.has_selfie ? 'selfie' : null].filter(Boolean).join(' and ')
  const deletes = theirs ? ` and deletes ${leaving ? 'your' : 'their'} ${theirs}` : ''

  async function onConfirm() {
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      await removePerson(day.id, person.id)
      onRemoved()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setBusy(false)
    }
  }

  return (
    <form
      className={leaving ? 'card panel delete-card' : 'remove-confirm'}
      onSubmit={(e) => {
        e.preventDefault()
        void onConfirm()
      }}
    >
      {leaving ? <h2>Leave “{day.name}”?</h2> : <b>Remove {person.name}?</b>}
      <p>
        {leaving ? `This takes you out of the day${deletes}.` : `This takes ${person.name} out of the day${deletes}.`}
        {day.built && person.photo_count > 0 && ` The episode drops ${leaving ? 'your' : 'their'} photos until the day is built again.`} It can't be undone.
      </p>
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      <div className="delete-actions">
        <button className="btn" type="button" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
        <button className="btn danger" type="submit" disabled={busy}>
          {busy ? (leaving ? 'Leaving…' : 'Removing…') : leaving ? 'Leave day' : `Remove ${person.name}`}
        </button>
      </div>
    </form>
  )
}

const hostNote = (day: Day, amHost: boolean) =>
  amHost
    ? 'You are the host. Only you can build the day, when you think everyone is done.'
    : `${day.people.find((p) => p.id === day.host_person)?.name ?? 'The host'} is the host and builds the day when everyone is done. You can keep adding photos until then.`

const guestNote = (day: Day) => (day.has_episode ? 'The day is built. You can watch it now.' : "The host starts the build when everyone's in.")

/** The narrator's line, from the real counts. */
function teaserLine(day: Day): string {
  const top = [...day.people].sort((a, b) => b.photo_count - a.photo_count)[0]
  const everyone = day.people.length > 1 && day.people.every((p) => p.photo_count > 0)
  if (!top || top.photo_count === 0) return 'Nobody has added photos yet. The narrator waits, notebook open.'
  if (everyone) return `Everyone has added photos. ${top.name} added the most: ${top.photo_count}. Noted.`
  return `${top.name} added ${plural(top.photo_count, 'photo')}. The narrator is taking notes.`
}

/** "7 photos · 09:20 to 21:04": how many, and from when to when */
function photoLine(list: Photo[]): string {
  const timed = list.filter((p) => p.taken_at)
  const span = timed.length ? ` · ${clock(timed[0].taken_at)} to ${clock(timed[timed.length - 1].taken_at)}` : ''
  return plural(list.length, 'photo') + span
}

/** What the Room's skeleton needs from this day (cache.ts RoomShape); null before joining. */
function shapeOf(day: Day): Omit<RoomShape, 'missing' | 'photoLine'> | null {
  const meId = myPerson(day)
  const me = meId ? day.people.find((p) => p.id === meId) : undefined
  if (!me) return null
  const host = callerIsHost(day)
  return {
    title: day.name,
    me: me.name,
    host,
    built: day.has_episode,
    invite: !supabaseMode() || !!day.invite_token,
    pickable: host && !day.built,
    genre: day.genre,
    people: day.people.length,
    myPhotos: me.photo_count,
    hostNote: hostNote(day, host),
    teaser: teaserLine(day),
    guestNote: guestNote(day),
  }
}

/** The narrator warming up, with a line from the real counts. */
function Teaser({ day }: { day: Day }) {
  const line = teaserLine(day)
  return (
    <div className="teaser">
      <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true" style={{ flexShrink: 0 }}>
        <rect x="9" y="3" width="6" height="11" rx="3" />
        <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
      </svg>
      <div>
        <div className="who">Narrator, warming up</div>
        <div style={{ lineHeight: 1.5 }}>“{line}”</div>
      </div>
    </div>
  )
}

/** Your photos: the drop zone, upload progress, thumbnails and the "no time or place" warning. */
function MyPhotos({ dayId, me, onUploaded }: { dayId: string; me: Person; onUploaded: () => Promise<void> }) {
  // this page load's copy at once (cache.ts); until the first answer, the warning box as it was last time
  const [photos, setPhotos] = useState<Photo[] | null>(() => cachedPhotos(dayId, me.id))
  const [lastMissing] = useState(() => roomShape(dayId)?.missing ?? 0)
  const [lastLine] = useState(() => roomShape(dayId)?.photoLine ?? '')
  const [over, setOver] = useState(false)
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null)
  const [skipped, setSkipped] = useState<Upload['skipped']>([])
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      const list = await getPhotos(dayId, me.id)
      cachePhotos(dayId, me.id, list)
      rememberRoomShape(dayId, { missing: list.filter((p) => !p.has_time || !p.has_place).length, photoLine: photoLine(list) })
      setPhotos(list)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }, [dayId, me.id])

  // reload when the count from the poll changes (e.g. an upload from another tab)
  useEffect(() => {
    void load()
  }, [load, me.photo_count])

  async function upload(files: File[]) {
    if (!files.length || progress) return
    setError(null)
    setSkipped([])
    setProgress({ done: 0, total: files.length })
    const skippedAll: Upload['skipped'] = []
    try {
      let done = 0
      for (const part of chunks(files)) {
        const res = await uploadPhotos(dayId, me.id, part)
        skippedAll.push(...res.skipped)
        done += part.length
        setProgress({ done, total: files.length })
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setSkipped(skippedAll)
      setProgress(null)
      await Promise.all([load(), onUploaded()])
    }
  }

  function onDrop(e: DragEvent) {
    e.preventDefault()
    setOver(false)
    void upload([...e.dataTransfer.files])
  }

  const list = photos ?? []
  const missing = photos ? list.filter((p) => !p.has_time || !p.has_place).length : lastMissing

  return (
    <div className="card panel">
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', flexWrap: 'wrap', gap: 8 }}>
        <h2>Your photos, {me.name}</h2>
        <span className="muted" style={{ fontSize: 13 }}>
          {photos ? photoLine(list) : lastLine || (me.photo_count ? <SkText w={150} /> : '')}
        </span>
      </div>
      <label
        className={over ? 'drop over' : 'drop'}
        htmlFor="files"
        onDragOver={(e) => {
          e.preventDefault()
          setOver(true)
        }}
        onDragLeave={() => setOver(false)}
        onDrop={onDrop}
        aria-busy={!!progress}
      >
        <svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <rect x="3" y="5" width="18" height="14" rx="2" />
          <circle cx="9" cy="10" r="2" />
          <path d="M21 16l-5-5-8 8" />
        </svg>
        <div style={{ flex: 1 }}>
          <div style={{ fontWeight: 700, fontSize: 16 }}>
            {progress ? `Uploading ${progress.done} of ${progress.total}…` : 'Drop photos here or click to choose'}
          </div>
          {progress ? (
            <div className="bar">
              <i style={{ width: `${(progress.done / progress.total) * 100}%` }} />
            </div>
          ) : (
            <div className="muted" style={{ fontSize: 13, marginTop: 2 }}>
              Straight from your camera roll, so time and place are kept.
            </div>
          )}
        </div>
        <span className="btn primary" aria-hidden="true">
          Choose photos
        </span>
      </label>
      <input
        type="file"
        id="files"
        accept="image/*"
        multiple
        hidden
        disabled={!!progress}
        onChange={(e) => {
          const files = [...(e.target.files ?? [])]
          e.target.value = ''
          void upload(files)
        }}
      />
      {error && <div className="error" role="alert">{error}</div>}
      {photos === null && <ThumbsSkeleton count={me.photo_count} />}
      {list.length > 0 && (
        <div className="thumbs">
          {list.map((p) => {
            const lacks = !p.has_time ? 'No time' : !p.has_place ? 'No place' : null
            return (
              <div className="thumb" key={p.id} style={{ backgroundImage: `url("${steadyUrl(`${dayId}/${p.file}`, p.url)}")` }} title={lacks ? `${p.file.split('/').pop()}: ${lacks.toLowerCase()}` : p.file.split('/').pop()}>
                {p.has_time && <span className="t">{clock(p.taken_at)}</span>}
                {lacks && (
                  <span className="warn" aria-label={lacks}>
                    !
                  </span>
                )}
              </div>
            )
          })}
        </div>
      )}
      {missing > 0 && (
        <MissingWarning count={missing} />
      )}
      {skipped.length > 0 && (
        <div>
          <div className="muted" style={{ fontSize: 13, fontWeight: 600 }}>
            Skipped {plural(skipped.length, 'file')}
          </div>
          <ul className="skipped">
            {skipped.slice(0, 8).map((s, i) => (
              <li key={i}>
                {s.file}: {s.reason}
              </li>
            ))}
            {skipped.length > 8 && <li>and {skipped.length - 8} more</li>}
          </ul>
        </div>
      )}
    </div>
  )
}
