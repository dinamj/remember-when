/** How many days "Your days" listed last time, so its loading skeleton (Skeletons.tsx) shows that many cards. */
const DAY_COUNT_KEY = 'rw.dayCount'

/** Days.tsx keeps how many days the list had last time, so the next visit shows that many grey cards. */
export function rememberDayCount(n: number) {
  try {
    localStorage.setItem(DAY_COUNT_KEY, String(n))
  } catch {
    /* private mode: the default count */
  }
}

export function lastDayCount(): number {
  try {
    const n = Number(localStorage.getItem(DAY_COUNT_KEY))
    if (Number.isFinite(n) && n > 0) return Math.min(n, 12)
  } catch {
    /* private mode */
  }
  return 4
}
