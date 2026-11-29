// Cloudflare Pages Function: forwards every /api/... request to the API on Cloud Run, so the web app on Pages and its
// API share one origin (no CORS; the app's relative /api calls work as with Vite's proxy in development).
// The API's address (the Cloud Run URL) is the Pages
// project's environment variable API_ORIGIN (Settings, Variables and Secrets), set for production and preview.

export async function onRequest({ request, env }) {
  const api = (env.API_ORIGIN || '').replace(/\/+$/, '')
  if (!api) return new Response('API_ORIGIN is not set for this Pages project', { status: 503 })
  const url = new URL(request.url)
  const headers = new Headers(request.headers)
  headers.delete('host')
  headers.set('x-forwarded-host', url.host)
  headers.set('x-forwarded-proto', 'https')
  const hasBody = !['GET', 'HEAD'].includes(request.method)
  // redirect: 'manual' so the API's redirects (/files/... to signed Storage URLs) reach the browser as they are
  return fetch(api + url.pathname + url.search, {
    method: request.method,
    headers,
    body: hasBody ? request.body : undefined,
    redirect: 'manual',
  })
}
