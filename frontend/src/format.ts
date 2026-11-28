// Small text helpers shared by the screens.

/** "2026-07-18" -> "Saturday, 18 July". */
export function formatDate(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number)
  if (!y || !m || !d) return iso
  const date = new Date(Date.UTC(y, m - 1, d))
  const part = (o: Intl.DateTimeFormatOptions) => date.toLocaleDateString('en-GB', { ...o, timeZone: 'UTC' })
  return `${part({ weekday: 'long' })}, ${d} ${part({ month: 'long' })}`
}

/** "Mia", "Mia and Ben", "Mia, Jonas and Lea". */
export function joinNames(names: string[]): string {
  if (names.length <= 1) return names.join('')
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

/** Up to two initials: "Mia" -> "M", "Anna Lena" -> "AL". */
export function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean)
  return words
    .slice(0, 2)
    .map((w) => Array.from(w)[0] ?? '')
    .join('')
    .toUpperCase()
}

/** The photo's own local clock time, "09:20", from an ISO time with offset. */
export function clock(iso: string | null): string {
  return iso ? iso.slice(11, 16) : ''
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`
}
