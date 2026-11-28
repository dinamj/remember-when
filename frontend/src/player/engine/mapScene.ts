/* The map of the day: OpenStreetMap data for the day's area (the build's map step, backend/services/basemap.py; the
   Berlin fixture public/berlin-map.json in dev mode), painted in the scene colours.
   Overview texture for the whole area, a coarser outer ring around it out to the edge of what the camera sees (both
   with soft edges), sharper patches with small streets around the places, real buildings near
   them, forest trees around them, the places as map pins with their label and photo count, the routes between them
   as dots, the photos taken on the way as small framed pins along them, and the people as round avatars.
   Map is map, diorama is diorama: no place dioramas stand on the map. They only show in the place's
   own scene, which the camera reaches by diving down to the place's real spot (PlayerEngine.flyToPlace). */
import * as THREE from 'three';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import { legAt, U, type DayMap, type EpisodeModel, type PPerson, type PPhoto, type PPlace, type RouteLeg } from '../episode.ts';
import { clamp, fmt } from '../util.ts';
import { drawSelfieAvatar } from './faces.ts';
import { lightRig, type LightRig } from './lights.ts';
import { canvasTex, dotTexture, photoPin, pillSprite, placePin, rng } from './textures.ts';

export interface MapLeg extends RouteLeg {
  v: THREE.Vector3[];
  cum: number[];
  len: number;
  dots: THREE.Points;
  nDots: number;
}

/** A place on the map: a pin at its real spot, a flat ring on the ground around it, its label and photo count. */
export interface MapMarker {
  pl: PPlace; pin: THREE.Sprite; ring: THREE.Mesh; lbl: THREE.Sprite; badge: THREE.Sprite; parts: THREE.Object3D[];
  /** how far the label reaches below the pin's tip (screen units as PLACE_PIN_H; 0: not below): the group's avatars
   *  at this place stand under it, so they don't cover the place's name */
  under: number;
}

/** A photo taken on the way: its pin on the map. */
export interface WayPin {
  ph: PPhoto;
  pin: THREE.Sprite;
  /** the pin's scale at rest */
  pinScale: THREE.Vector2;
  /** popped: its photo is open in the panel */
  on: boolean;
  /** when it popped, and when the group last passed it in the walkthrough (performance.now) */
  since: number;
  passed: number;
}

// opening view: camera distance = span of the places × HOME_PER_SPAN (map units of 50 m), at least HOME_MIN.
const HOME_PER_SPAN = 1.13, HOME_MIN = 80;

/** the pin's height, as a fraction of the view height (the avatars are 0.042 across) */
const PIN_H = 0.046;
/** a place's pin, label and photo badge: heights on screen (same units); the label sits on the badge, the badge on the
 *  pin (or beside or below it: placeLabels). */
export const PLACE_PIN_H = 0.05;
const LBL_H = 0.030, BADGE_H = 0.024, TAG_GAP = 0.002, PIN_GAP = 0.004;
/** the ring on the ground around a place (map units of 50 m) and its opacity */
const RING_R = [0.9, 1.25] as const;
export const RING_OPACITY = 0.55;

export interface MapScene {
  scene: THREE.Scene;
  rig: LightRig;
  markers: MapMarker[];
  legs: MapLeg[];
  pins: WayPin[];
  avatars: { p: PPerson; s: THREE.Sprite }[];
  big: number;
  groupPos: THREE.Vector3;
  curLeg: MapLeg | null;
  home: { pos: THREE.Vector3; target: THREE.Vector3 };
}

/** the core map's edge fades into the outer ring (or, without one, into the background) over this band (m) */
const CORE_FADE_M = 800;

function paintMap(BM: Pick<DayMap, 'areas' | 'lines' | 'detail'>, g: CanvasRenderingContext2D, win: number[], w: number, h: number, detailKey?: string) {
  const [x0, z0, x1, z1] = win, sx = w / (x1 - x0), sz = h / (z1 - z0), mpp = 1 / sx;
  const X = (x: number) => (x - x0) * sx, Z = (z: number) => (z - z0) * sz;
  g.fillStyle = '#e8e2d3'; g.fillRect(0, 0, w, h);
  const poly = (list: number[][][] | undefined, col: string) => { if (!list) return; g.fillStyle = col; list.forEach((rings) => { g.beginPath(); rings.forEach((r) => { for (let i = 0; i < r.length; i += 2) if (i) g.lineTo(X(r[i]), Z(r[i + 1])); else g.moveTo(X(r[i]), Z(r[i + 1])); g.closePath(); }); g.fill('evenodd'); }); };
  poly(BM.areas.built, '#ddd5c4'); poly(BM.areas.grass, '#cadda9'); poly(BM.areas.cemetery, '#c3d5a8'); poly(BM.areas.park, '#bcd99a'); poly(BM.areas.wood, '#9fc47f'); poly(BM.areas.water, '#86b7d8');
  const lines = (list: number[][] | undefined, col: string, wm: number, minPx: number, dash?: number[]) => { if (!list) return; g.strokeStyle = col; g.lineWidth = Math.max(minPx, wm / mpp); g.lineCap = 'round'; g.lineJoin = 'round'; g.setLineDash(dash || []); g.beginPath(); list.forEach((l) => { for (let i = 0; i < l.length; i += 2) if (i) g.lineTo(X(l[i]), Z(l[i + 1])); else g.moveTo(X(l[i]), Z(l[i + 1])); }); g.stroke(); g.setLineDash([]); };
  if (detailKey) { const d = BM.detail[detailKey]; lines(d.path, '#e2d6b8', 2, 0.6, [4, 4]); lines(d.minor, '#ffffff', 7, 0.8); }
  lines(BM.lines.rail, '#c9c1b5', 4, 0.7);
  lines(BM.lines.transit ?? BM.lines.sbahn, '#bdb6aa', 5, 0.8);
  lines(BM.lines.tertiary, '#ffffff', 9, 0.8);
  lines(BM.lines.secondary, '#ffffff', 12, 1);
  lines(BM.lines.primary, '#fbf0d2', 15, 1.2);
  lines(BM.lines.trunk, '#f6dfa6', 18, 1.4);
  lines(BM.lines.motorway, '#f2d38e', 20, 1.6);
}

/** Fades a canvas's edges to transparent, softly (a smoothstep): fx, fz = the band's share of the width and height. */
function fadeEdges(g: CanvasRenderingContext2D, w: number, h: number, fx: number, fz: number) {
  g.globalCompositeOperation = 'destination-in';
  [[w, fx], [h, fz]].forEach(([len, f], i) => {
    const gr = i ? g.createLinearGradient(0, 0, 0, len) : g.createLinearGradient(0, 0, len, 0);
    [0, 0.25, 0.5, 0.75, 1].forEach((k) => { const a = k * k * (3 - 2 * k); gr.addColorStop(k * f, `rgba(0,0,0,${a})`); gr.addColorStop(1 - k * f, `rgba(0,0,0,${a})`); });
    g.fillStyle = gr; g.fillRect(0, 0, w, h);
  });
  g.globalCompositeOperation = 'source-over';
}

export function pointOn(leg: { v: THREE.Vector3[]; cum: number[]; len: number }, f: number): THREE.Vector3 {
  const d = clamp(f, 0, 1) * leg.len; let k = 1;
  while (k < leg.cum.length - 1 && leg.cum[k] < d) k++;
  const s = (d - leg.cum[k - 1]) / ((leg.cum[k] - leg.cum[k - 1]) || 1);
  return leg.v[k - 1].clone().lerp(leg.v[k], clamp(s, 0, 1));
}

/** Where the group is on the map at t (on a route, or waiting at one of its ends). */
export function routeAt(M: EpisodeModel, legs: MapLeg[], t: number): { p: THREE.Vector3; leg: number; wait?: boolean; f?: number } {
  if (!legs.length) return { p: new THREE.Vector3(M.places[0].map.x, 0.25, M.places[0].map.z), leg: -1 };
  const r = legAt(M, t);
  if (r.leg < 0) return { p: legs[0].v[0].clone(), leg: -1 };
  if (r.leg >= legs.length) { const L = legs[legs.length - 1]; return { p: L.v[L.v.length - 1].clone(), leg: legs.length }; }
  if (r.wait) return { p: legs[r.leg].v[0].clone(), leg: r.leg, wait: true };
  return { p: pointOn(legs[r.leg], r.f!), leg: r.leg, f: r.f };
}

/** A rectangle on screen, in the sprites' own units (a fixed-size sprite of scale h is h of these high), relative to
 *  the place's spot. */
interface Rect { x0: number; y0: number; x1: number; y1: number }
type TagSpot = 'above' | 'below' | 'left' | 'right';

/** Where a place's label and badge go, relative to its spot: the label on the badge, as one block, above the pin
 *  (lifted by lift), below the pin's tip, or beside the pin's head (aligned to the pin's side). */
function tagRects(lbl: THREE.Sprite, badge: THREE.Sprite, spot: TagSpot, lift: number): { lbl: Rect; badge: Rect } {
  const lw = lbl.scale.x, bw = badge.scale.x, h = LBL_H + TAG_GAP + BADGE_H, side = PLACE_PIN_H * 96 / 124 / 2 + 0.006;
  const y0 = spot === 'above' ? PLACE_PIN_H + PIN_GAP + lift : spot === 'below' ? -0.012 - h : PLACE_PIN_H * 0.6 - h / 2;
  const x = (w: number) => spot === 'left' ? -side - w : spot === 'right' ? side : -w / 2;
  return { badge: { x0: x(bw), x1: x(bw) + bw, y0, y1: y0 + BADGE_H }, lbl: { x0: x(lw), x1: x(lw) + lw, y0: y0 + BADGE_H + TAG_GAP, y1: y0 + h } };
}

function setTag(lbl: THREE.Sprite, badge: THREE.Sprite, r: { lbl: Rect; badge: Rect }) {
  lbl.center.set(-r.lbl.x0 / lbl.scale.x, -r.lbl.y0 / lbl.scale.y);
  badge.center.set(-r.badge.x0 / badge.scale.x, -r.badge.y0 / badge.scale.y);
}

/** Places the labels for the opening view cam (labels next to their pins, not stacked far above them).
 *  In the day's order, each place's label and badge go above its pin unless they'd overlap an earlier place's, cover
 *  another pin or leave the free part of the screen; then below the pin, then to its left or right, each nudged by
 *  the smallest step that clears (below: sideways while the pin stays under it; left and right: further out, up or
 *  down), whichever side is first free. Above and below slide sideways just enough to stay on screen. Only if no
 *  side is free, the label is lifted above the pin by just as much as clears the overlap.
 *  top, bottom: the bands the HUD and the narrator's subtitle cover (fractions of the view height). Fixed-size
 *  sprites, so this holds at any distance; decided again when the screen's shape changes (the opening view with it). */
export function placeLabels(S: MapScene, cam: THREE.PerspectiveCamera, top = 0, bottom = 0): void {
  type Tag = { lbl: Rect; badge: Rect };
  const k = cam.projectionMatrix.elements[5], pad = 0.004, edge = 0.008, step = 0.004;   // NDC per sprite unit
  const ax = cam.aspect / k, ay = 1 / k;                                                  // half the view, in sprite units
  const yTop = ay - 2 * ay * top, yBottom = -ay + 2 * ay * bottom;
  const spots = S.markers.map((m) => { const v = m.pin.position.clone().project(cam); return { x: v.x * ax, y: v.y * ay }; });
  const pinW = PLACE_PIN_H * 96 / 124;
  const pins = spots.map((q) => ({ x0: q.x - pinW / 2, x1: q.x + pinW / 2, y0: q.y - 0.003, y1: q.y + PLACE_PIN_H }));
  const hits = (a: Rect, b: Rect) => a.x0 < b.x1 + pad && b.x0 < a.x1 + pad && a.y0 < b.y1 + pad && b.y0 < a.y1 + pad;
  const range = (max: number, both: boolean) => { const out = [0]; for (let d = step; d <= max + 1e-9; d += step) out.push(d, ...(both ? [-d] : [])); return out; };
  const taken: Rect[] = [];
  S.markers.forEach((m, i) => {
    const others = pins.filter((_, j) => j !== i).concat(taken), q = spots[i];
    // on screen: the tag's rectangles moved by (dx, dy), slid sideways back onto the screen (above and below only)
    const place = (r: Tag, slide: boolean, dx = 0, dy = 0): Rect[] => [r.lbl, r.badge].map((x) => {
      const o = { x0: x.x0 + q.x + dx, x1: x.x1 + q.x + dx, y0: x.y0 + q.y + dy, y1: x.y1 + q.y + dy };
      const sx = !slide ? 0 : o.x0 < -ax + edge ? -ax + edge - o.x0 : o.x1 > ax - edge ? ax - edge - o.x1 : 0;
      return { ...o, x0: o.x0 + sx, x1: o.x1 + sx };
    });
    const local = (rs: Rect[]): Tag => { const [l, b] = rs.map((o) => ({ x0: o.x0 - q.x, x1: o.x1 - q.x, y0: o.y0 - q.y, y1: o.y1 - q.y })); return { lbl: l, badge: b }; };
    const free = (rs: Rect[]) => rs.every((r) => r.x0 >= -ax && r.x1 <= ax && r.y0 > yBottom + edge && r.y1 < yTop - edge && !others.some((o) => hits(r, o)));
    let pick: Rect[] | null = null;
    const h = LBL_H + TAG_GAP + BADGE_H, lw = m.lbl.scale.x;
    for (const spot of ['above', 'below', 'left', 'right'] as const) {
      const r = tagRects(m.lbl, m.badge, spot, 0), out = spot === 'left' ? -1 : 1;
      const moves = spot === 'above' ? [[0, 0]]
        : spot === 'below' ? range(Math.max(0, lw / 2 - pinW), true).map((dx) => [dx, 0])
          : range(0.03, false).flatMap((dx) => range(h / 2, true).map((dy) => [out * dx, dy])).sort((u, v) => Math.hypot(u[0], u[1]) - Math.hypot(v[0], v[1]));
      for (const [dx, dy] of moves) { const rs = place(r, spot === 'above' || spot === 'below', dx, dy); if (free(rs)) { pick = rs; break; } }
      if (pick) break;
    }
    // no side is free: lift above the pin, each time just past whatever it still overlaps
    for (let lift = 0, n = 0; !pick && n < 20; n++) {
      const rs = place(tagRects(m.lbl, m.badge, 'above', lift), true), b = rs.flatMap((r) => others.filter((o) => hits(r, o)));
      if (!b.length) pick = rs;
      else lift += Math.max(...b.map((o) => o.y1 + pad - Math.min(...rs.map((x) => x.y0)))) + 1e-4;
    }
    pick ??= place(tagRects(m.lbl, m.badge, 'above', 0), true);
    const tag = local(pick); setTag(m.lbl, m.badge, tag);
    m.under = Math.max(0, -Math.min(tag.lbl.y0, tag.badge.y0));
    taken.push(...pick);
  });
}

export function buildMapScene(M: EpisodeModel): MapScene {
  const BM = M.map;
  const scene = new THREE.Scene();
  const [bx0, bz0, bx1, bz1] = BM.bb, W = (bx1 - bx0) / U, D = (bz1 - bz0) / U, cx = (bx0 + bx1) / 2 / U, cz = (bz0 + bz1) / 2 / U;
  // ground: one overview texture for the day's area (as sharp as before the outer ring), its edge fading into the
  // outer ring: a larger, coarser map (water, forests, parks, major roads) that covers everything the camera sees and
  // fades into the background at its own edge, so no hard map border shows
  const TW = 4096, TH = Math.round(4096 * D / W), cf = BM.outer?.core_fade ?? CORE_FADE_M;
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(W, D), new THREE.MeshStandardMaterial({ map: canvasTex(TW, TH, (g) => { paintMap(BM, g, BM.bb, TW, TH); fadeEdges(g, TW, TH, cf / (W * U), cf / (D * U)); }), roughness: 0.95, transparent: true, depthWrite: false }));
  ground.rotation.x = -Math.PI / 2; ground.position.set(cx, 0, cz); ground.receiveShadow = true; ground.renderOrder = -1; scene.add(ground);
  if (BM.outer) {
    const O = BM.outer, [ox0, oz0, ox1, oz1] = O.bb, OW = ox1 - ox0, OD = oz1 - oz0;
    const ow = OW >= OD ? 4096 : Math.round(4096 * OW / OD), oh = OW >= OD ? Math.round(4096 * OD / OW) : 4096;
    const outer = new THREE.Mesh(new THREE.PlaneGeometry(OW / U, OD / U), new THREE.MeshStandardMaterial({ map: canvasTex(ow, oh, (g) => { paintMap({ ...O, detail: {} }, g, O.bb, ow, oh); fadeEdges(g, ow, oh, O.fade / OW, O.fade / OD); }), roughness: 0.95, transparent: true, depthWrite: false }));
    outer.rotation.x = -Math.PI / 2; outer.position.set((ox0 + ox1) / 2 / U, -0.02, (oz0 + oz1) / 2 / U); outer.renderOrder = -2; scene.add(outer);
  }
  // sharper patches with small streets and paths around the places (the map's own places: one per site)
  const detailAt = Object.entries(BM.detail).filter(([key]) => BM.places[key]).map(([key, d]) => ({ key, d, p: BM.places[key] }));
  detailAt.forEach(({ key, p }) => {
    const R = 1800, N = 2048, win = [p[0] - R, p[1] - R, p[0] + R, p[1] + R];
    const tex = canvasTex(N, N, (g) => { paintMap(BM, g, win, N, N, key); g.globalCompositeOperation = 'destination-in'; const gr = g.createRadialGradient(N / 2, N / 2, N * 0.3, N / 2, N / 2, N * 0.5); gr.addColorStop(0, 'rgba(0,0,0,1)'); gr.addColorStop(1, 'rgba(0,0,0,0)'); g.fillStyle = gr; g.fillRect(0, 0, N, N); });
    const m = new THREE.Mesh(new THREE.PlaneGeometry(2 * R / U, 2 * R / U), new THREE.MeshStandardMaterial({ map: tex, transparent: true, depthWrite: false, roughness: 0.95 }));
    m.material.polygonOffset = true; m.material.polygonOffsetFactor = -2; m.material.polygonOffsetUnits = -2;
    m.rotation.x = -Math.PI / 2; m.position.set(p[0] / U, 0.04, p[1] / U); m.receiveShadow = true; m.renderOrder = 1; scene.add(m);
  });
  // real buildings near the places (heights from OSM, slightly exaggerated), the places' own included: the camera
  // dives down to them before a place's scene opens
  const geos: THREE.BufferGeometry[] = [];
  detailAt.forEach(({ d }) => {
    (d.bld || []).forEach((b) => {
      const h = b[0], pts = b.slice(1);
      const sh = new THREE.Shape(); for (let i = 0; i < pts.length; i += 2) { const x = pts[i] / U, y = -pts[i + 1] / U; if (i) sh.lineTo(x, y); else sh.moveTo(x, y); }
      const geo = new THREE.ExtrudeGeometry(sh, { depth: Math.min(h, 60) * 1.5 / U, bevelEnabled: false, curveSegments: 1 }); geo.rotateX(-Math.PI / 2); geos.push(geo);
    });
  });
  if (geos.length) { const bm = new THREE.Mesh(mergeGeometries(geos), new THREE.MeshStandardMaterial({ color: '#f2ede4', roughness: 0.85, flatShading: true })); bm.castShadow = bm.receiveShadow = true; scene.add(bm); geos.forEach((g) => g.dispose()); }
  // forest trees around the places
  const tr = BM.trees, nT = tr.length / 2;
  const treeGeo = new THREE.ConeGeometry(0.2, 0.62, 6); treeGeo.translate(0, 0.31, 0);
  const trees = new THREE.InstancedMesh(treeGeo, new THREE.MeshStandardMaterial({ color: '#ffffff', roughness: 0.9, flatShading: true }), nT);
  const tm = new THREE.Matrix4(), tc = new THREE.Color(), TRR = rng(11);
  for (let i = 0; i < nT; i++) { const sc = 0.7 + TRR() * 0.7; tm.makeScale(sc, sc * (0.9 + TRR() * 0.5), sc).setPosition(tr[i * 2] / U, 0, tr[i * 2 + 1] / U); trees.setMatrixAt(i, tm); trees.setColorAt(i, tc.set(['#6e9f6e', '#7fae72', '#5f8f62', '#86b06e'][Math.floor(TRR() * 4)])); }
  trees.castShadow = true; trees.receiveShadow = true; scene.add(trees);
  // the places: a pin at the real spot, a ring on the ground around it, the label and the photo count above the pin
  const PLACES = M.places;
  // the opening view frames all places: the camera's distance follows how far apart they are (Berlin: 16 km, so the
  // view from about 18 km; a day within 2 km gets a much closer view), never closer than HOME_MIN
  const xs = PLACES.map((p) => p.map.x), zs = PLACES.map((p) => p.map.z);
  const span = Math.max(Math.max(...xs) - Math.min(...xs), (Math.max(...zs) - Math.min(...zs)) * 1.6, 0);
  const homeDist = Math.max(HOME_MIN, span * HOME_PER_SPAN);
  const ringGeo = new THREE.RingGeometry(RING_R[0], RING_R[1], 48); ringGeo.rotateX(-Math.PI / 2);
  const markers: MapMarker[] = [];
  PLACES.forEach((pl) => {
    const at = new THREE.Vector3(pl.map.x, 0.3, pl.map.z);
    const pin = placePin(PLACE_PIN_H); pin.position.copy(at); scene.add(pin);
    const ring = new THREE.Mesh(ringGeo, new THREE.MeshBasicMaterial({ color: '#23252a', transparent: true, opacity: RING_OPACITY, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -4, polygonOffsetUnits: -4 }));
    ring.position.set(pl.map.x, 0.06, pl.map.z); ring.renderOrder = 2; scene.add(ring);
    // above the pin to start with; placeLabels moves them where they don't overlap another place's at the opening view
    const badge = pillSprite(pl.count + ' photos', '#7a5ce6', '#ffffff', BADGE_H, true); badge.position.copy(at); scene.add(badge);
    const lbl = pillSprite(pl.name + ' · ' + fmt(pl.from), 'rgba(255,255,255,0.97)', '#23252a', LBL_H, true); lbl.position.copy(at); scene.add(lbl);
    setTag(lbl, badge, tagRects(lbl, badge, 'above', 0));
    const parts = [pin, ring, lbl, badge]; parts.forEach((o) => { o.userData.place = pl.id; });
    markers.push({ pl, pin, ring, lbl, badge, parts, under: 0 });
  });
  // the trip: violet dots along each route
  const dotTex = dotTexture('#ffffff');
  const legs: MapLeg[] = M.routes.map((leg) => {
    const v: THREE.Vector3[] = []; for (let k = 0; k < leg.pts.length; k += 2) v.push(new THREE.Vector3(leg.pts[k] / U, 0.25, leg.pts[k + 1] / U));
    const cum = [0]; for (let k = 1; k < v.length; k++) cum.push(cum[k - 1] + v[k].distanceTo(v[k - 1]));
    const base = { v, cum, len: cum[cum.length - 1] };
    const dots: THREE.Vector3[] = []; for (let d = 0; d <= base.len; d += 0.42) dots.push(pointOn(base, d / base.len));
    const geo = new THREE.BufferGeometry().setFromPoints(dots); geo.setAttribute('color', new THREE.Float32BufferAttribute(new Float32Array(dots.length * 3), 3));
    const pts = new THREE.Points(geo, new THREE.PointsMaterial({ size: 7, sizeAttenuation: false, map: dotTex, vertexColors: true, transparent: true, alphaTest: 0.4, depthWrite: false }));
    pts.renderOrder = 4; scene.add(pts);
    return { ...leg, ...base, dots: pts, nDots: dots.length };
  });
  // photos taken on the way: a pin where each was taken, in the photographer's colour
  const pins: WayPin[] = M.wayPhotos.map((ph) => {
    const pin = photoPin(ph.thumb || ph.url, M.P[ph.by]?.color || '#7a5ce6', PIN_H); pin.position.set(ph.way!.x, 0.3, ph.way!.z); pin.userData.way = ph.id; scene.add(pin);
    return { ph, pin, pinScale: new THREE.Vector2(pin.scale.x, pin.scale.y), on: false, since: 0, passed: -Infinity };
  });
  // stations on the way
  const st = Object.values(BM.stations).map((p) => new THREE.Vector3(p[0] / U, 0.3, p[1] / U));
  const stPts = new THREE.Points(new THREE.BufferGeometry().setFromPoints(st), new THREE.PointsMaterial({ size: 11, sizeAttenuation: false, map: dotTexture('#ffffff', '#2f9a52'), transparent: true, alphaTest: 0.4, depthWrite: false }));
  stPts.renderOrder = 5; scene.add(stPts);
  // avatars: fixed size, always readable
  const avatars = M.people.map((p) => {
    const c = document.createElement('canvas'); c.width = c.height = 128; const g = c.getContext('2d')!;
    g.fillStyle = '#ffffff'; g.beginPath(); g.arc(64, 64, 62, 0, 7); g.fill(); g.fillStyle = p.color; g.beginPath(); g.arc(64, 64, 52, 0, 7); g.fill();
    g.fillStyle = p.ink; g.font = '800 60px Inter, Arial'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText(p.name[0], 64, 68);
    const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace;
    // the selfie inside a ring of their colour, once it has loaded
    if (p.selfie) drawSelfieAvatar(p.selfie, c, t, 64, 64, 45);
    const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: t, depthTest: false, sizeAttenuation: false })); s.scale.set(0.042, 0.042, 1); s.center.set(0.5, 0.15); s.renderOrder = 12; scene.add(s);
    return { p, s };
  });
  scene.fog = new THREE.Fog('#f3ead2', 420, 1300);
  const rig = lightRig(scene, 60, true); rig.sun.shadow.normalBias = 0.08; rig.sun.shadow.bias = -0.0002;
  // the middle of all places' bounding box, so places far apart (the lake, 16 km west) are all in view
  const mid = new THREE.Vector3((Math.min(...xs) + Math.max(...xs)) / 2, 0, (Math.min(...zs) + Math.max(...zs)) / 2 + 4);
  const dir = new THREE.Vector3(0, 300, 190).normalize();
  return { scene, rig, markers, legs, pins, avatars, big: 60, groupPos: new THREE.Vector3(), curLeg: null, home: { pos: mid.clone().addScaledVector(dir, homeDist), target: mid } };
}
