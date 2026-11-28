import { useEffect, useState } from 'react'
import { reduceMotion } from './util.ts'

/** The narrator line over the bottom of the stage, typed out two characters at a time. */
export default function Subtitle({ who, text, seq }: { who: string; text: string; seq: number }) {
  return (
    <div className="subtitle">
      <span className="who">{who}</span>
      <TypedLine key={seq} text={text} />
    </div>
  )
}

function TypedLine({ text }: { text: string }) {
  const [n, setN] = useState(() => (reduceMotion() ? text.length : 0))
  useEffect(() => {
    if (n >= text.length) return
    const id = window.setInterval(() => setN((i) => { const next = i + 2; if (next >= text.length) window.clearInterval(id); return next }), 18)
    return () => window.clearInterval(id)
    // runs once per line (the component is keyed by the line)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text])
  return <span className="line">{text.slice(0, n)}</span>
}
