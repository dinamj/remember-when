// "Who am I" per day, remembered in this browser (no accounts). localStorage can be missing or throw (private mode,
// blocked storage), so every access is wrapped; without it the app still works, it just forgets on reload.

const hostKey = (dayId: string) => `lore.host.${dayId}`
const meKey = (dayId: string) => `lore.me.${dayId}`

function read(key: string): string | null {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

function write(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key)
    else localStorage.setItem(key, value)
  } catch {
    // storage unavailable: nothing to remember
  }
}

/** This browser created the day. */
export function isHost(dayId: string): boolean {
  return read(hostKey(dayId)) === '1'
}

export function setHost(dayId: string): void {
  write(hostKey(dayId), '1')
}

/** The person id this browser joined the day as, or null. */
export function getMe(dayId: string): string | null {
  return read(meKey(dayId))
}

export function setMe(dayId: string, personId: string): void {
  write(meKey(dayId), personId)
}

export function clearMe(dayId: string): void {
  write(meKey(dayId), null)
}
