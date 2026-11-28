// Which backend the API runs (GET /api/config) and, with Supabase, the login behind every API call.
//
// Local backend: no logins; "who am I" per day lives in localStorage (me.ts).
// Supabase backend: everyone signs in anonymously on their first visit (supabase-js keeps the session in localStorage
// and refreshes its token), and the API knows the caller from the token: the day JSON says which person is theirs
// (`me`) and whether they are the host (`is_host`). Nothing about accounts shows in the UI.

import { createClient, type SupabaseClient } from '@supabase/supabase-js'

export type Config = { backend: 'local' } | { backend: 'supabase'; supabaseUrl: string | null; publishableKey: string | null }

let config: Config = { backend: 'local' }
let client: SupabaseClient | null = null

/** A start-up failure the app shows instead of a blank page. */
export class StartError extends Error {}

/** True when the API runs on Supabase (logins, signed photo URLs, invite tokens). Valid after startSession(). */
export const supabaseMode = () => config.backend === 'supabase'

let starting: Promise<void> | null = null

/** Reads /api/config and, on Supabase, makes sure there is a login: the stored session, else a new anonymous one.
 *  One run at a time (React's StrictMode starts effects twice: two runs would make two anonymous users); after a
 *  failure the next call tries again. */
export function startSession(): Promise<void> {
  starting ??= start().catch((err) => {
    starting = null
    throw err
  })
  return starting
}

async function start(): Promise<void> {
  let res: Response
  try {
    res = await fetch('/api/config', { headers: { Accept: 'application/json' } })
  } catch {
    throw new StartError("Can't reach the app's server. Is it running?")
  }
  if (!res.ok) throw new StartError(`The app's server answered ${res.status}. Is it running?`)
  config = (await res.json()) as Config
  if (config.backend !== 'supabase') return
  if (!config.supabaseUrl || !config.publishableKey)
    throw new StartError('The server runs on Supabase but has no SUPABASE_URL or SUPABASE_PUBLISHABLE_KEY.')
  client ??= createClient(config.supabaseUrl, config.publishableKey, {
    auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: false },
  })
  const unreachable = new StartError("Can't reach the sign-in service right now. Check the connection and try again.")
  try {
    const { data, error } = await client.auth.getSession()
    if (error) throw error
    if (data.session) return
    const signIn = await client.auth.signInAnonymously()
    if (signIn.error) throw signIn.error
  } catch (err) {
    // network failures reach us as AuthRetryableFetchError (status 0) or a TypeError
    const status = (err as { status?: number }).status
    if (!status || status >= 500) throw unreachable
    throw new StartError("Couldn't sign you in: " + (err instanceof Error ? err.message : String(err)))
  }
}

/** The current access token (supabase-js refreshes it when it is about to run out), or null in the local backend. */
export async function accessToken(): Promise<string | null> {
  if (!client) return null
  const { data } = await client.auth.getSession()
  return data.session?.access_token ?? null
}

/** After a 401: one forced refresh. The new token, or null when the session can't be refreshed. */
export async function refreshedToken(): Promise<string | null> {
  if (!client) return null
  const { data, error } = await client.auth.refreshSession()
  return error ? null : (data.session?.access_token ?? null)
}
