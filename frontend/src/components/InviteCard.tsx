import QRCode from 'qrcode'
import { useEffect, useRef, useState } from 'react'

/** "Invite friends": the join link as a QR code, plus a copy button. */
export default function InviteCard({ dayId }: { dayId: string }) {
  const link = `${window.location.origin}/d/${dayId}/join`
  const canvas = useRef<HTMLCanvasElement>(null)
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
    try {
      await navigator.clipboard.writeText(link)
      setCopied('yes')
    } catch {
      setCopied('failed')
    }
  }

  return (
    <div className="card panel">
      <h2>Invite friends</h2>
      <div className="invite">
        <canvas className="qr" ref={canvas} role="img" aria-label="QR code for the invite link" />
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, minWidth: 0, flex: 1 }}>
          <div className="linkrow">
            <span title={link}>{link.replace(/^https?:\/\//, '')}</span>
            <button className="btn" style={{ minHeight: 34, padding: '0 12px', fontSize: 13 }} type="button" onClick={copy}>
              {copied === 'yes' ? 'Copied' : 'Copy'}
            </button>
          </div>
          <span className="muted" style={{ fontSize: 12 }} role="status">
            {copied === 'failed' ? 'Copying is blocked here. Select the link and copy it.' : 'No account needed. The link is all they need.'}
          </span>
        </div>
      </div>
    </div>
  )
}
