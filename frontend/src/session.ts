// Which backend the API runs (GET /api/config) and, with Supabase, the login behind every API call.
//
// Local backend: no logins; "who am I" per day lives in localStorage (me.ts).
// Supabase backend: sign-in comes first, with Google: without a Google session every URL shows the
// landing page (screens/Landing.tsx). supabase-js keeps the session in localStorage and refreshes its token, and the
// API knows the caller from the token: the day JSON says which person is theirs (`me`) and whether they are the host
// (`is_host`).
//
// Old anonymous sessions (from when everyone signed in anonymously first) count as signed out,
// but are kept: "Continue with Google" links Google to them, so the user id and its days stay. If that Google account
// is already someone's login (another phone, or before clearing site data), the browser signs in with Google instead
// and asks the API to move this browser's days over (POST /api/me/merge with the anonymous login's token, kept in
// sessionStorage meanwhile). The name and email shown come from supabase-js here; the API only ever uses the user id.

import { createClient, type AuthError, type Session, type SupabaseClient } from '@supabase/supabase-js'
import { clearCache } from './cache.ts'

export type Config =
  | { backend: 'local' }
  | { backend: 'supabase'; supabaseUrl: string | null; publishableKey: string | null }

let config: Config = { backend: 'local' }
let client: SupabaseClient | null = null

/** A start-up failure the app shows instead of a blank page. */
export class StartError extends Error {}

/** True when the API runs on Supabase (logins, signed photo URLs, invite tokens). Valid after startSession(). */
export const supabaseMode = () => config.backend === 'supabase'

let starting: Promise<void> | null = null

/** Reads /api/config and, on Supabase, the stored session (none: the landing page asks to sign in), after finishing
 *  a return from Google. One run at a time (React's StrictMode starts effects twice, and a Google code works only
 *  once); after a failure the next call tries again. */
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
  if (!client) {
    // PKCE: Google sends back a one-time ?code= instead of tokens in the URL. detectSessionInUrl off: start() handles
    // the return itself (finishGoogle), including the second trip to Google that the merge needs.
    client = createClient(config.supabaseUrl, config.publishableKey, {
      auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: false, flowType: 'pkce' },
    })
    client.auth.onAuthStateChange((_event, session) => setAccount(session))
  }
  const unreachable = new StartError("Can't reach the sign-in service right now. Check the connection and try again.")
  try {
    const back = returned
    returned = null   // once: a retry after a failed start must not use the code again
    if (back && (await finishGoogle(client, back))) return new Promise<void>(() => {})   // off to Google
    const { data, error } = await client.auth.getSession()
    if (error) throw error
    setAccount(data.session)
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

/** Still 401 after the refresh: the login is gone (signed out elsewhere, deleted) or isn't a Google one. Shows the
 *  landing page, which makes no API calls, so nothing retries. A Google session is dropped from this browser; an
 *  anonymous one is kept, since "Continue with Google" links Google to it and keeps its days. */
export async function sessionRefused(): Promise<void> {
  if (!client) return
  const { data } = await client.auth.getSession()
  if (data.session && !data.session.user.is_anonymous) {
    await client.auth.signOut({ scope: 'local' })
    setAccount(null)   // also when signing out failed (offline): the landing page, not another round of 401s
  } else setAccount(data.session)
}

// ------------------------------------------------------------------ the account in the top bar

/** Who is signed in, for the landing page and the top bar only (never for a decision: the API decides from the
 *  token). An anonymous account is an old session from when everyone signed in anonymously: signed out, but kept for linking Google. */
export type Account = { userId: string; anonymous: boolean; email: string | null; name: string | null; demo: boolean }
type AccountState = { account: Account | null; notice: string | null }

let state: AccountState = { account: null, notice: null }
const listeners = new Set<() => void>()

function update(changes: Partial<AccountState>): void {
  state = { ...state, ...changes }
  listeners.forEach((fn) => fn())
}

function setAccount(session: Session | null): void {
  const u = session?.user
  const meta = (u?.user_metadata ?? {}) as Record<string, unknown>
  const text = (v: unknown) => (typeof v === 'string' && v.trim() ? v.trim() : null)
  // the shared demo account (backend/demo.py): app_metadata, which only the server can set
  const demo = (u?.app_metadata as Record<string, unknown> | undefined)?.demo === true
  const account = u ? { userId: u.id, anonymous: !!u.is_anonymous, email: text(u.email), name: text(meta.full_name) ?? text(meta.name), demo } : null
  const had = state.account
  if (had && account && had.userId === account.userId && had.anonymous === account.anonymous && had.email === account.email && had.name === account.name && had.demo === account.demo) return
  update({ account })
}

/** For useSyncExternalStore: the account (null in the local backend, before start and when signed out) and a
 *  one-line notice after coming back from Google. */
export function subscribeAccount(fn: () => void): () => void {
  listeners.add(fn)
  return () => void listeners.delete(fn)
}
export const accountState = (): AccountState => state
export const clearNotice = (): void => update({ notice: null })

/** Signed in with Google (or another real login): the app's screens instead of the landing page. */
export const signedIn = (a: Account | null): boolean => !!a && !a.anonymous

// ------------------------------------------------------------------ Google sign-in

const PENDING = 'remember-when.google'        // sessionStorage: 'link' or 'signin', set just before leaving for Google
const FROM_TOKEN = 'remember-when.google.from'  // sessionStorage: the anonymous login's access token, for the merge
const RETURN_PARAMS = ['code', 'error', 'error_code', 'error_description']

function session(key: string, value?: string | null): string | null {
  try {
    if (value === null) sessionStorage.removeItem(key)
    else if (value !== undefined) sessionStorage.setItem(key, value)
    return sessionStorage.getItem(key)
  } catch {
    return null   // storage blocked: Google sign-in then just doesn't come back to a merge
  }
}

type Return = { step: string; code: string | null; error: string | null; errorCode: string | null }

/** Coming back from Google: what it sent (?code= or an error, in the query or the hash), read and taken out of the
 *  address bar when this module loads, before the router reads the URL. Only when this tab left for Google. */
function readReturn(): Return | null {
  const step = session(PENDING)
  if (!step || typeof window === 'undefined') return null
  const url = new URL(window.location.href)
  const hash = new URLSearchParams(url.hash.slice(1))
  const get = (k: string) => url.searchParams.get(k) ?? hash.get(k)
  const ret = { step, code: get('code'), error: get('error'), errorCode: get('error_code') }
  if (!ret.code && !ret.error && !ret.errorCode) {
    // e.g. the back button on Google's page: nothing came back, and the session (if any) is as it was
    session(PENDING, null)
    session(FROM_TOKEN, null)
    return null
  }
  RETURN_PARAMS.forEach((k) => url.searchParams.delete(k))
  if (RETURN_PARAMS.some((k) => hash.has(k))) url.hash = ''
  window.history.replaceState(window.history.state, '', url.toString())
  return ret
}

let returned = readReturn()

/** Where Google sends the browser back: the page it started from. */
function here(): string {
  const { origin, pathname, search } = window.location
  return origin + pathname + search
}

/** One short sentence for a failed start of Google sign-in. */
function googleError(error: AuthError): string {
  const text = `${error.code ?? ''} ${error.message}`.toLowerCase()
  if (text.includes('not enabled') || text.includes('manual_linking_disabled') || text.includes('provider_disabled'))
    return "Google sign-in isn't switched on for this app yet."
  if (!error.status) return "Can't reach the sign-in service right now. Try again in a moment."
  return "Google sign-in didn't start. Try again in a moment."
}

/** "Continue with Google" on the landing page. Without a session: a plain Google sign-in. With an old anonymous
 *  session: link Google to it (same user id, its days stay). Back on this same URL either way (an invite link keeps
 *  its ?t=). Returns an error sentence, or null while the browser leaves for Google. */
export async function continueWithGoogle(): Promise<string | null> {
  if (!client) return "Google sign-in isn't available here."
  const { data } = await client.auth.getSession()
  const link = !!data.session?.user.is_anonymous
  session(PENDING, link ? 'link' : 'signin')
  const options = { redirectTo: here() }
  const { error } = link
    ? await client.auth.linkIdentity({ provider: 'google', options })
    : await client.auth.signInWithOAuth({ provider: 'google', options })
  if (!error) return null
  session(PENDING, null)
  return googleError(error)
}

/** Back from Google. Returns true when the browser is leaving for Google again (the account already existed). */
async function finishGoogle(c: SupabaseClient, ret: Return): Promise<boolean> {
  session(PENDING, null)
  if (ret.code) {
    const { error } = await c.auth.exchangeCodeForSession(ret.code)
    if (error) {
      session(FROM_TOKEN, null)
      update({ notice: "Google sign-in didn't finish. Try again." })
    } else if (ret.step === 'signin') {
      await mergeEarlierLogin(c)
    } else {
      update({ notice: 'Your days are kept with your Google account now.' })
    }
    return false
  }
  if (ret.errorCode === 'identity_already_exists' && ret.step === 'link') {
    // This Google account is already someone's login: sign in with it instead, and bring this browser's days along.
    // The anonymous login's token is kept for the merge (valid for an hour; Google takes a minute at most).
    const { data } = await c.auth.getSession()
    if (data.session?.user.is_anonymous) session(FROM_TOKEN, data.session.access_token)
    session(PENDING, 'signin')
    const { error } = await c.auth.signInWithOAuth({ provider: 'google', options: { redirectTo: here() } })
    if (!error) return true
    session(PENDING, null)
    session(FROM_TOKEN, null)
    update({ notice: googleError(error) })
    return false
  }
  // cancelled on Google's page (access_denied), or anything else Auth refused
  session(FROM_TOKEN, null)
  update({ notice: ret.error === 'access_denied' ? 'Google sign-in was cancelled.' : "Google sign-in didn't work. Try again later." })
  return false
}

/** After signing in with Google: if this browser had an anonymous login whose linking found the Google account
 *  already in use, move that login's days to it (POST /api/me/merge). A plain sign-in has nothing to move. */
async function mergeEarlierLogin(c: SupabaseClient): Promise<void> {
  const from = session(FROM_TOKEN)
  session(FROM_TOKEN, null)
  if (!from) return
  const { data } = await c.auth.getSession()
  const token = data.session?.access_token
  let moved: { days: string[] } | null = null
  try {
    const res = await fetch('/api/me/merge', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify({ from_token: from }),
    })
    if (res.ok) moved = (await res.json()) as { days: string[] }
  } catch {
    // network: same message as a refusal
  }
  if (!moved) update({ notice: "The days of this browser couldn't be moved to your Google account." })
  else if (moved.days.length) update({ notice: 'The days of this browser are in your Google account now.' })
}

// ------------------------------------------------------------------ the demo login

/** The signed-in account is the shared demo account: the app shows the demo day and explains, instead of doing, every
 *  change (components/NotInDemo.tsx). Display only: the API refuses every change for it anyway (backend/demo.py). */
export const isDemo = (): boolean => !!state.account?.demo

/** "Try the demo": the API makes the demo account's session (backend/demo.py: a magic link it redeems itself, so no
 *  password exists anywhere) and supabase-js takes it over, refreshing it like any other. Log out works as for
 *  Google. Returns an error sentence, or null when signed in. */
export async function continueAsDemo(): Promise<string | null> {
  if (!client) return "The demo isn't available here."
  let tokens: { access_token: string; refresh_token: string }
  try {
    const res = await fetch('/api/demo-login', { method: 'POST', headers: { Accept: 'application/json' } })
    if (!res.ok) return "The demo didn't open. Try again in a moment."
    tokens = await res.json()
  } catch {
    return "Can't reach the app's server right now."
  }
  const { data, error } = await client.auth.setSession(tokens)
  if (error) return "The demo didn't open. Try again in a moment."
  setAccount(data.session)
  return null
}

/** Log out on this browser only; the landing page follows. Returns an error sentence, or null. */
export async function signOut(): Promise<string | null> {
  if (!client) return null
  const { error } = await client.auth.signOut({ scope: 'local' })   // 'global' (the default) would sign out every phone
  if (error) return "Couldn't sign out. Try again."
  clearCache()
  setAccount(null)
  return null
}
