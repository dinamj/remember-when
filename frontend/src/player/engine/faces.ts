// The people's selfies in the player: drawn into their round avatars on the map, instead of the first letter.
// Someone without a selfie keeps the letter. (The figures in the scenes keep their plain heads.)
import * as THREE from 'three';

/** Where in a selfie the face usually is: centred across, a bit above the middle up and down. */
const FACE_UP = 0.38;

/** The square to cut from a w × h photo around the face: [sx, sy, side], in pixels. */
export function faceSquare(w: number, h: number): [number, number, number] {
  const side = Math.min(w, h);
  return [(w - side) / 2, (h - side) * FACE_UP, side];
}

/** Draws a selfie into the circle of a map avatar once it has loaded (the letter shows until then, or if it fails). */
export function drawSelfieAvatar(url: string, canvas: HTMLCanvasElement, tex: THREE.Texture, cx: number, cy: number, r: number): void {
  const img = new Image();
  img.crossOrigin = 'anonymous';   // signed Supabase URLs are on another origin; without this the canvas can't be uploaded
  img.onload = () => {
    const g = canvas.getContext('2d')!;
    const [sx, sy, side] = faceSquare(img.naturalWidth, img.naturalHeight);
    g.save();
    g.beginPath(); g.arc(cx, cy, r, 0, Math.PI * 2); g.clip();
    g.drawImage(img, sx, sy, side, side, cx - r, cy - r, r * 2, r * 2);
    g.restore();
    tex.needsUpdate = true;
  };
  img.src = url;
}
