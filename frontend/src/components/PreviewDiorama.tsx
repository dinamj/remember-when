// The preview next to the forms: the lake of the Berlin test day (Jonas at the grill, Lea in her
// camping chair, Mia at the picnic table, Ben eating) as a live diorama to turn, move and zoom, on the logo's sky.
// Used on the landing page, Create, Join and Build. Overlays (a narrator quote, a caption) go in as children; they
// let the pointer through (base.css, .preview-diorama), so a drag anywhere moves the scene.
import { useEffect, useRef, type ReactNode } from 'react'
import lake from '../dev/examples/berlin-lake.json'
import type { SceneLayout } from '../three/sceneKit.ts'
import { SceneView } from '../three/sceneView.ts'

/** Without its photo markers: an example, not someone's day. */
const EXAMPLE: SceneLayout = { ...(lake as unknown as SceneLayout), photos: [] }

export default function PreviewDiorama({ className = '', hint = true, children }: { className?: string; hint?: boolean; children?: ReactNode }) {
  const stage = useRef<HTMLDivElement>(null)

  // one view per mount, freed on unmount (StrictMode mounts twice). Light like the landing page's used to be: pixel
  // ratio at most 1.5, shadows drawn once, paused while hidden or off screen (SceneView). Late-afternoon sun.
  useEffect(() => {
    const view = new SceneView(stage.current!, EXAMPLE, { lite: true, lateDay: true, pan: true })
    // touches: a vertical swipe still scrolls the page (phones), a sideways drag turns, two fingers zoom and move
    const canvas = stage.current!.querySelector('canvas')
    if (canvas) canvas.style.touchAction = 'pan-y'
    return () => view.dispose()
  }, [])

  return (
    <div className={`preview-diorama ${className}`} ref={stage}>
      {hint && <p className="diorama-hint">Drag to turn · right-drag to move · scroll to zoom</p>}
      {children}
    </div>
  )
}
