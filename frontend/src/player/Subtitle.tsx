import { useEffect, useState, type ReactNode } from 'react'
import { reduceMotion } from './util.ts'

/** The narrator line over the bottom of the stage, typed out two characters at a time.
 *  A slim frosted pill (design B): an orange dot marks the narrator, two small bars a paused-state
 *  instruction; any other speaker ("Photo by Mia") is named in front of the line. Hidden while there is no text. */
export default function Subtitle({ who, text, seq }: { who: string; text: string; seq: number }) {
  const kind = who === 'Narrator' ? 'narrator' : who === 'Paused' ? 'paused' : 'other'
  const lead = kind === 'other' ? <><span className="who">{who}</span> </> : <span className="sr">{who}: </span>
  return (
    <div className={'say subtitle ' + kind} hidden={!text}>
      {kind !== 'other' && <span className="cue" aria-hidden="true" />}
      <TypedLine key={seq} lead={lead} text={text} />
    </div>
  )
}

/** The whole line sits invisibly under the typed part, so the pill has its final size from the first character. */
function TypedLine({ lead, text }: { lead: ReactNode; text: string }) {
  const [n, setN] = useState(() => (reduceMotion() ? text.length : 0))
  useEffect(() => {
    if (n >= text.length) return
    const id = window.setInterval(() => setN((i) => { const next = i + 2; if (next >= text.length) window.clearInterval(id); return next }), 18)
    return () => window.clearInterval(id)
    // runs once per line (the component is keyed by the line)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text])
  return (
    <p className="lines">
      <span className="ghost" aria-hidden="true">{lead}{text}</span>
      <span className="line">{lead}{text.slice(0, n)}</span>
    </p>
  )
}
