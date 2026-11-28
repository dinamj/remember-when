import QRCode from 'qrcode'
import { useEffect, useRef, useState } from 'react'
import { copyText, linksOnlyWorkHere, shareOrigin } from '../links.ts'

/** "Invite friends": the join link as a QR code, plus a copy button. token: the day's invite token (Supabase
 *  backend, the host only), which the link must carry: /d/<id>/join?t=<token>. */
export default function InviteCard({ dayId, token }: { dayId: string; token?: string }) {
  const link = `${shareOrigin()}/d/${dayId}/join` + (token ? `?t=${encodeURIComponent(token)}` : '')
  const localOnly = linksOnlyWorkHere()
  const canvas = useRef<HTMLCanvasElement>(null)
  const linkText = useRef<HTMLSpanElement>(null)
  const [copied, setCopied] = useState<'yes' | 'failed' | null>(null)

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
    const id = window.setTimeout(() => setCopied(null), 2000)
    return () => window.clearTimeout(id)
  }, [copied])

  async function copy() {
    if (await copyText(link)) return setCopied('yes')
    setCopied('failed')
    // select the link, so it can be copied by hand
    const span = linkText.current
    if (span) window.getSelection()?.selectAllChildren(span)
  }

  return (
    <div className="card panel">
      <h2>Invite friends</h2>
      <div className="invite">
        <canvas className="qr" ref={canvas} role="img" aria-label="QR code for the invite link" />
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, minWidth: 0, flex: 1 }}>
          <div className="linkrow">
            <span ref={linkText} title={link}>{link.replace(/^https?:\/\//, '')}</span>
            <button className="btn" style={{ minHeight: 34, padding: '0 12px', fontSize: 13 }} type="button" onClick={copy}>
              {copied === 'yes' ? 'Copied' : 'Copy'}
            </button>
          </div>
          <span className="muted" style={{ fontSize: 12 }} role="status">
            {copied === 'failed'
              ? 'Copying is blocked here. Select the link and copy it.'
              : localOnly
                ? 'This link only works on this computer. For phones on the same Wi-Fi, start the app with ./dev.sh --lan.'
                : 'No account needed. The link is all they need.'}
          </span>
        </div>
      </div>
    </div>
  )
}
