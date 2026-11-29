import QRCode from 'qrcode'
import { useEffect, useRef, useState } from 'react'
import { copyText, shareOrigin } from '../links.ts'

/** "Invite friends": the join link as a QR code, a "Copy link" button and, where the device has a share sheet, a
 *  share button (paper plane). The link itself isn't written out, and no hints about how the app runs (it
 *  should read like the deployed app). token: the day's invite token (Supabase backend, the host only), which the
 *  link must carry: /d/<id>/join?t=<token>. */
export default function InviteCard({ dayId, token }: { dayId: string; token?: string }) {
  const link = `${shareOrigin()}/d/${dayId}/join` + (token ? `?t=${encodeURIComponent(token)}` : '')
  const canvas = useRef<HTMLCanvasElement>(null)
  const [copied, setCopied] = useState(false)
  const canShare = typeof navigator.share === 'function'

  useEffect(() => {
    const c = canvas.current
    if (!c) return
    // drawn at 2x for sharp edges; the .qr class sets the size on screen
    QRCode.toCanvas(c, link, { width: 192, margin: 1, color: { dark: '#23252a', light: '#ffffff' } })
      .then(() => {
        c.style.width = ''
        c.style.height = ''
      })
      .catch(() => {})
  }, [link])

  useEffect(() => {
    if (!copied) return
    const id = window.setTimeout(() => setCopied(false), 2000)
    return () => window.clearTimeout(id)
  }, [copied])

  async function copy() {
    if (await copyText(link)) return setCopied(true)
    // copying blocked (rare): the share sheet if there is one, else the link in a box to copy by hand
    if (canShare) return share()
    window.prompt('Copy the invite link', link)
  }

  async function share() {
    try {
      await navigator.share({ title: 'Remember When', text: 'Add your photos of our day', url: link })
    } catch {
      // closed without sharing: nothing to do
    }
  }

  return (
    <div className="card panel">
      <h2>Invite friends</h2>
      <div className="invite">
        <canvas className="qr" ref={canvas} role="img" aria-label="QR code for the invite link" />
        <div className="invite-side">
          <p className="muted">Friends scan the code or open the link to add their photos.</p>
          <div className="invite-actions">
            <button className="btn" type="button" onClick={() => void copy()}>
              <LinkIcon />
              <span role="status">{copied ? 'Link copied' : 'Copy link'}</span>
            </button>
            {canShare && (
              <button className="btn invite-share" type="button" onClick={() => void share()} aria-label="Share the invite link" title="Share">
                <PlaneIcon />
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

/** Icons in the top bar's style: a 24-grid stroke in currentColor. */
function LinkIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ flexShrink: 0 }}>
      <path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7" />
      <path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7" />
    </svg>
  )
}

function PlaneIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M22 2 11 13" />
      <path d="M22 2 15 22l-4-9-9-4z" />
    </svg>
  )
}
