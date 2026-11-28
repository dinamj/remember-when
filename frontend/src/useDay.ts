import { useCallback, useEffect, useState } from 'react'
import { ApiError, getDay, getPalette, type Day, type PaletteColor } from './api.ts'

type DayState = {
  day: Day | null
  /** set when loading failed; notFound when the day doesn't exist */
  error: string | null
  notFound: boolean
  reload: () => Promise<void>
  setDay: (day: Day) => void
}

/** The day, loaded once and then every pollMs (0 = no polling). Keeps the last good copy if a poll fails.
 *  t: the invite token from the join link (Supabase backend), so the join screen can show the day before joining. */
export function useDay(dayId: string, pollMs = 0, t: string | null = null): DayState {
  const [day, setDay] = useState<Day | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notFound, setNotFound] = useState(false)

  const reload = useCallback(async () => {
    try {
      const d = await getDay(dayId, t)
      setDay(d)
      setError(null)
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) setNotFound(true)
      setError(err instanceof Error ? err.message : String(err))
    }
  }, [dayId, t])

  useEffect(() => {
    void reload()
    if (!pollMs) return
    const id = window.setInterval(() => void reload(), pollMs)
    return () => window.clearInterval(id)
  }, [reload, pollMs])

  return { day, error, notFound, reload, setDay }
}

let paletteCache: Promise<PaletteColor[]> | null = null

/** The people palette, fetched once per page load. */
export function usePalette(): PaletteColor[] {
  const [palette, setPalette] = useState<PaletteColor[]>([])
  useEffect(() => {
    let alive = true
    paletteCache ??= getPalette().catch((err) => {
      paletteCache = null
      throw err
    })
    paletteCache.then((p) => alive && setPalette(p)).catch(() => {})
    return () => {
      alive = false
    }
  }, [])
  return palette
}
