// Cloudflare Pages Function: forwards every /api/... request to the API on Cloud Run, so the web app on Pages and its
// API share one origin (no CORS; the app's relative /api calls work as with Vite's proxy in development).
// A new Cloud Run URL goes here.
const API = 'https://remember-when-568226021192.europe-west1.run.app'

export async function onRequest({ request }) {
  const url = new URL(request.url)
  const headers = new Headers(request.headers)
  headers.delete('host')
  headers.set('x-forwarded-host', url.host)
  headers.set('x-forwarded-proto', 'https')
  const hasBody = !['GET', 'HEAD'].includes(request.method)
  // redirect: 'manual' so the API's redirects (/files/... to signed Storage URLs) reach the browser as they are
  return fetch(API + url.pathname + url.search, {
    method: request.method,
    headers,
    body: hasBody ? request.body : undefined,
    redirect: 'manual',
  })
}
