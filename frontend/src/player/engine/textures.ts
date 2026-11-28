// Canvas textures and sprites of the player: map labels, photo badges, name tags, route dots, ceremony banners.
import * as THREE from 'three';

export function canvasTex(w: number, h: number, draw: (g: CanvasRenderingContext2D, w: number, h: number) => void): THREE.CanvasTexture {
  const c = document.createElement('canvas'); c.width = w; c.height = h;
  draw(c.getContext('2d')!, w, h);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4; return t;
}

/** Text on a solid background, fitted to the width (banners, the podium's numbers). aspect: width / height. */
export function textTex(text: string, bg: string, fg: string, aspect: number): THREE.CanvasTexture {
  const w = 1024, h = Math.max(64, Math.round(1024 / Math.max(aspect, 0.5)));
  return canvasTex(w, h, (g) => {
    g.fillStyle = bg; g.fillRect(0, 0, w, h); if (!text) return;
    g.fillStyle = fg; g.textAlign = 'center'; g.textBaseline = 'middle';
    let s = Math.floor(h * 0.5); g.font = '800 ' + s + 'px Arial';
    while (g.measureText(text).width > w * 0.86 && s > 12) { s -= 4; g.font = '800 ' + s + 'px Arial'; }
    g.fillText(text, w / 2, h / 2 + s * 0.04);
  });
}

/** A rounded label. fixed: the same size on screen at any distance (h is then a fraction of the view height). */
export function pillSprite(text: string, bg: string, fg: string, h?: number, fixed?: boolean): THREE.Sprite {
  const fs = 44, pad = 26; const c = document.createElement('canvas'); const g = c.getContext('2d')!;
  g.font = '700 ' + fs + 'px Inter, Arial'; const tw = Math.ceil(g.measureText(text).width);
  c.width = tw + pad * 2; c.height = fs + 30; g.font = '700 ' + fs + 'px Inter, Arial';
  const r = c.height / 2; g.fillStyle = bg; g.beginPath(); g.roundRect(0, 0, c.width, c.height, r); g.fill();
  g.fillStyle = fg; g.textBaseline = 'middle'; g.fillText(text, pad, c.height / 2 + 2);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace;
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: t, depthTest: false, transparent: true, sizeAttenuation: !fixed }));
  const hh = h || 0.34; s.scale.set(hh * c.width / c.height, hh, 1); s.renderOrder = 10; return s;
}

/** Light name tags over the figures: smaller, normal case, semi-bold, a see-through background, a dot
 *  in the person's colour, and a bit higher so the head stays visible. */
export function nameTag(text: string, color: string | undefined, h?: number): THREE.Sprite {
  const fs = 40, pad = 18, dot = 14, gap = 10; const c = document.createElement('canvas'); const g = c.getContext('2d')!;
  g.font = '600 ' + fs + 'px Inter, Arial'; const tw = Math.ceil(g.measureText(text).width);
  c.width = pad + dot + gap + tw + pad; c.height = fs + 22; g.font = '600 ' + fs + 'px Inter, Arial';
  g.fillStyle = 'rgba(255,255,255,0.62)'; g.beginPath(); g.roundRect(0, 0, c.width, c.height, c.height / 2); g.fill();
  g.fillStyle = color || '#7a5ce6'; g.beginPath(); g.arc(pad + dot / 2, c.height / 2, dot / 2, 0, 7); g.fill();
  g.fillStyle = 'rgba(35,37,42,0.88)'; g.textBaseline = 'middle'; g.fillText(text, pad + dot + gap, c.height / 2 + 2);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace;
  const sp = new THREE.Sprite(new THREE.SpriteMaterial({ map: t, depthTest: false, transparent: true }));
  const hh = h || 0.26; sp.scale.set(hh * c.width / c.height, hh, 1); sp.renderOrder = 10; return sp;
}

/** Draws an image into a box, cropped to fill it (object-fit: cover), with rounded corners. */
function drawCover(g: CanvasRenderingContext2D, img: HTMLImageElement, x: number, y: number, w: number, h: number, r: number | number[]) {
  const iw = img.naturalWidth, ih = img.naturalHeight; if (!iw || !ih) return;
  const k = Math.max(w / iw, h / ih), sw = w / k, sh = h / k;
  g.save(); g.beginPath(); g.roundRect(x, y, w, h, r); g.clip();
  g.drawImage(img, (iw - sw) / 2, (ih - sh) * 0.4, sw, sh, x, y, w, h);   // a bit above centre: faces
  g.restore();
}

const loadImage = (src: string, done: (img: HTMLImageElement) => void) => {
  if (!src) return;
  // crossOrigin: signed URLs on Supabase come from another origin; without CORS the canvas would be tainted and WebGL
  // would refuse it as a texture (Storage answers with Access-Control-Allow-Origin: *)
  const img = new Image(); img.crossOrigin = 'anonymous'; img.decoding = 'async'; img.onload = () => done(img); img.src = src;
};

/** A photo taken on the way, on the map: a small framed thumbnail in the photographer's colour on a short pin, the same
 *  size at any distance (h: fraction of the view height). Its tip (the sprite's centre) stands on the spot. The frame
 *  stays light until the photo has loaded. */
export function photoPin(src: string, color: string, h: number): THREE.Sprite {
  const W = 112, H = 124, m = 8, fw = W - 2 * m, fh = 82, tip = H - 4;
  const c = document.createElement('canvas'); c.width = W; c.height = H; const g = c.getContext('2d')!;
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace;
  const draw = (img?: HTMLImageElement) => {
    g.clearRect(0, 0, W, H);
    g.save(); g.shadowColor = 'rgba(35,37,42,0.28)'; g.shadowBlur = 6; g.shadowOffsetY = 2;
    g.fillStyle = color; g.beginPath(); g.roundRect(m, m, fw, fh, 14);
    g.moveTo(W / 2 - 11, m + fh - 1); g.lineTo(W / 2, tip - 6); g.lineTo(W / 2 + 11, m + fh - 1); g.fill(); g.restore();
    g.fillStyle = '#efeafd'; g.beginPath(); g.roundRect(m + 6, m + 6, fw - 12, fh - 12, 9); g.fill();
    if (img) drawCover(g, img, m + 6, m + 6, fw - 12, fh - 12, 9);
    g.fillStyle = '#ffffff'; g.beginPath(); g.arc(W / 2, tip - 3, 4, 0, 7); g.fill();
    g.fillStyle = color; g.beginPath(); g.arc(W / 2, tip - 3, 2.4, 0, 7); g.fill();
    t.needsUpdate = true;
  };
  draw(); loadImage(src, draw);
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: t, depthTest: false, transparent: true, sizeAttenuation: false }));
  s.scale.set(h * W / H, h, 1); s.center.set(0.5, 0); s.renderOrder = 11; return s;
}

/** A place on the map: a round pin in ink with a white dot, the same size at any distance (h: fraction of the view
 *  height). Its tip (the sprite's centre) stands on the spot. */
export function placePin(h: number): THREE.Sprite {
  const W = 96, H = 124, cx = 48, cy = 44, r = 34, tip = 118;
  const t = canvasTex(W, H, (g) => {
    g.save(); g.shadowColor = 'rgba(35,37,42,0.3)'; g.shadowBlur = 7; g.shadowOffsetY = 2;
    // the sides of the point touch the circle (tangents from the tip)
    const a = Math.acos(r / (tip - cy)), ao = Math.acos((r + 5) / (tip + 4 - cy));
    g.fillStyle = '#ffffff'; g.beginPath(); g.arc(cx, cy, r + 5, Math.PI / 2 + ao, Math.PI / 2 - ao); g.lineTo(cx, tip + 4); g.closePath(); g.fill(); g.restore();
    g.fillStyle = '#23252a'; g.beginPath(); g.arc(cx, cy, r, Math.PI / 2 + a, Math.PI / 2 - a); g.lineTo(cx, tip - 2); g.closePath(); g.fill();
    g.fillStyle = '#ffffff'; g.beginPath(); g.arc(cx, cy, 13, 0, 7); g.fill();
  });
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: t, depthTest: false, transparent: true, sizeAttenuation: false }));
  s.scale.set(h * W / H, h, 1); s.center.set(0.5, (H - tip) / H); s.renderOrder = 11; return s;
}

export function dotTexture(fill: string, ring?: string): THREE.CanvasTexture {
  return canvasTex(64, 64, (g) => { g.beginPath(); g.arc(32, 32, 28, 0, 7); g.fillStyle = ring || fill; g.fill(); if (ring) { g.beginPath(); g.arc(32, 32, 17, 0, 7); g.fillStyle = fill; g.fill(); } });
}

/** Small mesh helpers, with a material cache per engine (so dispose() can free them). */
export class MeshKit {
  private cache = new Map<string, THREE.Material>();

  mat(color: string, kind?: 'glow' | 'basic'): THREE.Material {
    const key = color + '|' + (kind || 'flat');
    const hit = this.cache.get(key); if (hit) return hit;
    let m: THREE.Material;
    if (kind === 'glow') m = new THREE.MeshStandardMaterial({ color, emissive: color, emissiveIntensity: 0.5, roughness: 0.5 });
    else if (kind === 'basic') m = new THREE.MeshBasicMaterial({ color });
    else m = new THREE.MeshStandardMaterial({ color, roughness: 0.85, flatShading: true });
    this.cache.set(key, m); return m;
  }

  add(geo: THREE.BufferGeometry, m: THREE.Material, x: number, y: number, z: number, parent: THREE.Object3D): THREE.Mesh {
    const o = new THREE.Mesh(geo, m); o.position.set(x || 0, y || 0, z || 0); o.castShadow = true; o.receiveShadow = true; parent.add(o); return o;
  }

  box(w: number, h: number, d: number, m: THREE.Material, x: number, y: number, z: number, p: THREE.Object3D): THREE.Mesh {
    return this.add(new THREE.BoxGeometry(w, h, d), m, x, y, z, p);
  }

  cyl(rt: number, rb: number, h: number, m: THREE.Material, x: number, y: number, z: number, p: THREE.Object3D, seg?: number): THREE.Mesh {
    return this.add(new THREE.CylinderGeometry(rt, rb, h, seg || 8), m, x, y, z, p);
  }

  dispose(): void { this.cache.forEach((m) => m.dispose()); this.cache.clear(); }
}

/** Seeded randomness for the map trees (Park-Miller), so they look the same on every load. */
export function rng(seed: number): () => number {
  let s = seed % 2147483647; if (s <= 0) s += 2147483646;
  return () => { s = (s * 16807) % 2147483647; return (s - 1) / 2147483646; };
}
