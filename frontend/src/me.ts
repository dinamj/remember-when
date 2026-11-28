// "Who am I" per day. Local backend (no accounts): remembered in this browser. localStorage can be missing or throw
// (private mode, blocked storage), so every access is wrapped; without it the app still works, it just forgets on
// reload. Supabase backend: the API knows the caller from the login and says so in the day (`me`, `is_host`);
// myPerson() and amHost() pick the right source, the rest of this file is for the local backend only.

import type { Day } from './api.ts'
import { supabaseMode } from './session.ts'

/** The caller's person id in the day, or null before joining. */
export function myPerson(day: Day): string | null {
  return supabaseMode() ? (day.me ?? null) : getMe(day.id)
}

/** The caller may change and build the day. Local: whoever joined from the browser that created the day; before
 *  that, that browser. Supabase: the login that created it. */
export function amHost(day: Day): boolean {
  if (supabaseMode()) return !!day.is_host
  return day.host_person ? day.host_person === getMe(day.id) : isHost(day.id)
}

const hostKey = (dayId: string) => `remember-when.host.${dayId}`
const meKey = (dayId: string) => `remember-when.me.${dayId}`
/** The same key under the app's old name, still read so a browser keeps its days. */
const oldKey = (key: string) => key.replace(/^remember-when\./, 'lore.')

function read(key: string): string | null {
  try {
    return localStorage.getItem(key) ?? localStorage.getItem(oldKey(key))
  } catch {
    return null
  }
}

function write(key: string, value: string | null): void {
  try {
    localStorage.removeItem(oldKey(key))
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
