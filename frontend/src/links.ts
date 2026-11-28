// Links other people open (the invite link, the episode link) and copying them. On the host's machine the page is
// usually open on localhost, which a phone can't reach: in LAN mode (`./dev.sh --lan`) the links use the machine's
// address on the Wi-Fi instead. Opened any other way (the LAN address itself, a tunnel), the page's own origin is used.

const LOCAL = new Set(['localhost', '127.0.0.1', '[::1]', '::1'])

const onLocalhost = () => LOCAL.has(window.location.hostname)

/** The origin to put in links for other people's phones. */
export function shareOrigin(): string {
  const { protocol, port, origin } = window.location
  if (onLocalhost() && __LAN_HOST__) return `${protocol}//${__LAN_HOST__}${port ? ':' + port : ''}`
  return origin
}

/** True when links point at localhost, so nobody else can open them (not started with --lan). */
export const linksOnlyWorkHere = () => onLocalhost() && !__LAN_HOST__

/** Copies text. navigator.clipboard only exists in a secure context (https or localhost), not on a phone that opened
 *  the app via http://<LAN address>; there the old execCommand way still works. False if neither did. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // blocked: try the old way
  }
  const focused = document.activeElement instanceof HTMLElement ? document.activeElement : null
  const area = document.createElement('textarea')
  area.value = text
  area.setAttribute('readonly', '')
  area.style.cssText = 'position:fixed;top:0;left:0;opacity:0;font-size:16px' // 16px: no zoom on iOS
  document.body.appendChild(area)
  try {
    area.select()
    area.setSelectionRange(0, text.length) // iOS ignores select()
    return document.execCommand('copy')
  } catch {
    return false
  } finally {
    area.remove()
    focused?.focus()
  }
}
