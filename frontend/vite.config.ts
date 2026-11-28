import { networkInterfaces } from 'node:os'
import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'

// LAN mode (`./dev.sh --lan`, or LAN=1): the web app listens on all interfaces, so phones on the same Wi-Fi can open
// it. Off by default: there are no accounts, so anyone on the network could open every day on this machine.
// The API stays on 127.0.0.1; phones reach it through the /api proxy below.
const lan = !!process.env.LAN && process.env.LAN !== '0'

/** This machine's address on the local network: LAN_HOST if set, else the Wi-Fi's IPv4 (en0 on a Mac), else another
 *  wired/Wi-Fi one. Skips loopback, link-local and virtual interfaces (VPN tunnels, bridges, AirDrop, VMs, Docker). */
function lanAddress(): string | null {
  if (process.env.LAN_HOST) return process.env.LAN_HOST
  const virtual = /^(lo|utun|tun|tap|bridge|awdl|llw|anpi|ap\d|gif|stf|vmnet|vboxnet|docker|br-|veth|zt|tailscale|wg)/
  const found: { name: string; address: string }[] = []
  for (const [name, list] of Object.entries(networkInterfaces())) {
    if (virtual.test(name)) continue
    for (const a of list ?? []) {
      if (a.family === 'IPv4' && !a.internal && !a.address.startsWith('169.254.')) found.push({ name, address: a.address })
    }
  }
  const rank = (n: string) => (n === 'en0' || /^wl/.test(n) ? 0 : /^(en|eth)/.test(n) ? 1 : 2)
  found.sort((a, b) => rank(a.name) - rank(b.name))
  return found[0]?.address ?? null
}

const lanHost = lan ? lanAddress() : null

// The scene renderer for the visual review (npm run build:render): render.html alone, with relative paths, into
// dist-render/, which backend/services/render.py opens in headless Chromium. Not part of the app's build.
const renderPage = !!process.env.RENDER_PAGE

/** Prints the address for phones after Vite's own start banner. */
function phoneUrl(): Plugin {
  return {
    name: 'phone-url',
    apply: 'serve',
    configureServer(server) {
      const print = server.printUrls
      server.printUrls = () => {
        print()
        const addr = server.httpServer?.address()
        const port = addr && typeof addr === 'object' ? addr.port : server.config.server.port
        const say = (s: string) => server.config.logger.info(s)
        if (lanHost) {
          say(`\n  \x1b[1mPhones on the same Wi-Fi:\x1b[0m \x1b[36mhttp://${lanHost}:${port}\x1b[0m (the invite link and QR use it)`)
          say('  LAN mode: anyone on this network can open the days on this machine.\n')
        } else {
          say('\n  LAN mode, but no network address found: is Wi-Fi on? Set LAN_HOST=<ip> to choose one.\n')
        }
      }
    },
  }
}

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), ...(lan ? [phoneUrl()] : [])],
  ...(renderPage ? { base: './', publicDir: false, build: { outDir: 'dist-render', emptyOutDir: true, rollupOptions: { input: 'render.html' } } } : {}),
  define: {
    // the host for invite and share links when the page is open on localhost ('' when not in LAN mode); see links.ts
    __LAN_HOST__: JSON.stringify(lanHost ?? ''),
  },
  server: {
    port: 5173,
    strictPort: true,
    host: lan ? true : 'localhost',
    // The API (FastAPI, backend/) runs on 8000; the page calls it as /api/...
    proxy: {
      '/api': process.env.API_URL || 'http://127.0.0.1:8000',
    },
  },
})
