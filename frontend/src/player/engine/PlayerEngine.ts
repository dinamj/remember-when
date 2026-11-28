// The player's three.js side: renderer, camera, orbit controls, the map and place scenes, camera flights, picking and
// the render loop. Plain TypeScript, owned by the Player screen through a ref; dispose() frees everything.
// The walkthrough and everything on top of the stage (HUD, subtitle, photo panel, timeline) live outside, in
// ../controller.ts and the React components; they drive the engine through the methods below and hear back from it
// through EngineEvents.
//
// The award ceremony's stage is ./ceremonyScene.ts: built on first use, shown as the scene 'ceremony'.
//
// Map is map, diorama is diorama: the map shows only the map, with a pin per place. Entering a place,
// the camera dives down to the place's real spot until the map's buildings fill the view (flyToPlace), then the map
// cross-fades into the place's scene, which starts from the same direction and keeps zooming in (enterFromMap).
// Leaving is the reverse (leaveToMap). The cross-fade renders the scene being left into a render target and lays it
// over the new one (see `layer` and drawLayer).
//
// Nothing loads or compiles when a place opens (the dive stopped for a second or two before the place
// showed): right after the map is up, preparePlace gets every place ready in turn: its poles' photos (small copies)
// loaded and on the GPU, its shaders compiled for the screen and for the cross-fade's render target, which the map's
// shaders are compiled for too. A frame that takes long anyway (another tab, a slow machine) pauses the flights and the
// cross-fade instead of jumping them ahead.
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { createSceneKit, type SceneKit } from '../../three/sceneKit.ts';
import { attachWheelZoom } from '../../three/wheelZoom.ts';
import { isTravelling, personWhere, type EpisodeModel, type PPhoto, type PPole } from '../episode.ts';
import { RULES } from '../rules.ts';
import { clamp, ease, reduceMotion } from '../util.ts';
import { applyLight } from './lights.ts';
import { buildMapScene, placeLabels, RING_OPACITY, routeAt, type MapScene } from './mapScene.ts';
import { buildPlaceScene, ensurePoleTextures, type PlaceScene } from './placeScene.ts';
import { CeremonyScene } from './ceremonyScene.ts';
import { MeshKit } from './textures.ts';

export interface EngineEvents {
  /** a place on the map (its pin, ring or label) was clicked */
  onPlaceClick?: (placeId: string) => void;
  /** a photo pole was clicked */
  onPoleClick?: (pole: PPole) => void;
  /** a photo taken on the way was clicked on the map */
  onWayPhotoClick?: (ph: PPhoto) => void;
  /** the pointer is over a place, a pole or a photo on the way (the tooltip), or over nothing (null); x, y relative to the stage */
  onHover?: (h: { text: string; x: number; y: number } | null) => void;
  /** the user started turning or zooming the camera */
  onUserMove?: () => void;
}

interface Tween {
  p0: THREE.Vector3; p1: THREE.Vector3; t0: THREE.Vector3; t1: THREE.Vector3; start: number; dur: number; res: () => void;
  /** a zoom: the distance changes evenly in log scale (each step the same share closer), the direction turns on the
   *  sphere, and the target keeps the same share of its way left as the distance (so the place stays in view) */
  zoom?: { d0: number; d1: number; s0: THREE.Spherical; s1: THREE.Spherical };
  /** the flight's easing (default: ease in and out) */
  curve?: (f: number) => number;
}

/** The scene being left during a cross-fade: drawn into a render target with its own camera (which keeps zooming:
 *  each second the distance changes by zoomK), and laid over the new scene, fading out. */
interface FadeLayer { key: string; scene: THREE.Scene; cam: THREE.PerspectiveCamera; target: THREE.Vector3; dir: THREE.Vector3; d0: number; zoomK: number; curve: (f: number) => number; start: number; dur: number }

// Easings for the dive and the rise, so the motion carries on through the cross-fade instead of stopping before it:
// the dive speeds up and arrives at full speed, the map layer then slows down while it fades. On the way out the place
// pulls back faster and faster while it fades.
const ACC = 0.4;
const inThenLinear = (f: number) => (f < ACC ? f * f / (2 * ACC) : f - ACC / 2) / (1 - ACC / 2);
const outQuad = (f: number) => 1 - (1 - f) * (1 - f), inQuad = (f: number) => f * f, outCubic = (f: number) => 1 - Math.pow(1 - f, 3);

const TEXTURE_KEYS = ['map', 'alphaMap', 'emissiveMap', 'normalMap', 'roughnessMap', 'metalnessMap', 'aoMap'] as const;
const FOLLOW_NEAR = new THREE.Vector3(0, 13, 15), FOLLOW_FAR = new THREE.Vector3(0, 48, 54);
const UP = new THREE.Vector3(0, 1, 0);
/** the trip camera's offset from the group: from higher up on long routes */
const followOffset = (leg: { m: number } | null) => (leg && leg.m > RULES.followFarOverM ? FOLLOW_FAR : FOLLOW_NEAR);
/** photos on the way show on the map from this close (map units of 50 m), fading out until PIN_FADE_FAR */
const PIN_FADE_NEAR = 60, PIN_FADE_FAR = 100;
/** entering a place: the map camera ends this far from the place's spot (map units of 50 m; 250 m), looking down at
 *  between DIVE_ELEV radians (the place scene's own view, clamped) */
const DIVE_DIST = 5, DIVE_ELEV = [0.55, 1.1] as const;
/** on a dive or a rise, the pins, labels, avatars and photos fade out below OVERLAY_FADE[1] (map units from what the
 *  camera looks at) and are gone at OVERLAY_FADE[0], so the map's buildings are all you see before a place opens */
/** the bands at the top and bottom of the stage that the HUD's cards and the narrator's subtitle cover (px): map
 *  labels keep out of them at the opening view (placeLabels) */
const HUD_TOP_PX = 72, SUBTITLE_PX = 104;
const OVERLAY_FADE = [7, 14] as const;
/** a place opens from this many times its home distance, zooming in (the diorama about half the view across) */
const PLACE_FROM_K = 1.5;
/** a frame longer than this (ms) counts as a hitch: flights and cross-fades carry on where they were */
const STALL_MS = 100;

export class PlayerEngine {
  /** 'map', a place id or 'ceremony' */
  active = 'map';
  /** the award ceremony's stage, once it has been opened */
  ceremony: CeremonyScene | null = null;
  /** called after each frame is drawn, with the canvas (the render spike in frontend/spike/render/ draws it into its own canvas) */
  onFrame: ((canvas: HTMLCanvasElement) => void) | null = null;
  /** set by the walkthrough: the camera follows the group along the route */
  follow = false;
  /** set by the walkthrough: the camera orbits slowly */
  playing = false;

  private readonly M: EpisodeModel;
  private readonly stage: HTMLElement;
  private readonly canvas: HTMLCanvasElement;
  private readonly renderer: THREE.WebGLRenderer;
  private readonly camera: THREE.PerspectiveCamera;
  private readonly controls: OrbitControls;
  private readonly removeWheelZoom: () => void;
  private readonly kit: SceneKit;
  private readonly mk = new MeshKit();
  private readonly texLoader = new THREE.TextureLoader();
  private readonly raycaster = new THREE.Raycaster();
  private readonly pointer = new THREE.Vector2();
  private readonly resizeObserver: ResizeObserver;
  private readonly events: EngineEvents;
  private readonly map: MapScene;
  private readonly places: Record<string, PlaceScene> = {};
  private tween: Tween | null = null;
  private t = 0;
  private lastNow = performance.now();
  private disposed = false;
  /** the stage's size the canvas was last fitted to (CSS px) */
  private size: [number, number] = [0, 0];
  private readonly camPos = new THREE.Vector3();
  private readonly camGoal = new THREE.Vector3();
  private readonly onColor = new THREE.Color('#7a5ce6');
  private readonly offColor = new THREE.Color('#bcaef0');
  /** on a dive into a place or the rise out of it: the map's overlays fade by the camera's distance (OVERLAY_FADE) */
  private fadeNear = false;
  /** the scene being left during a cross-fade, its render target and the quad that lays it over the new one */
  private layer: FadeLayer | null = null;
  private layerRT: THREE.WebGLRenderTarget | null = null;
  private layerQuad: { scene: THREE.Scene; cam: THREE.OrthographicCamera; mat: THREE.ShaderMaterial } | null = null;
  private readonly tmpV = new THREE.Vector3();
  /** preparePlace's work per place (and 'map': the map's shaders for the render target) */
  private readonly prepared: Record<string, Promise<void>> = {};
  /** draws to run at the start of the next frame, before the frame's own (preparePlace) */
  private readonly warmups: (() => void)[] = [];

  constructor(stage: HTMLElement, model: EpisodeModel, events: EngineEvents = {}) {
    this.M = model;
    this.stage = stage;
    this.events = events;
    // our own canvas, first in the stage so the HUD stays on top; a fresh one per engine (StrictMode mounts twice)
    const canvas = document.createElement('canvas');
    canvas.setAttribute('aria-label', '3D replay of the day: a map with places, and 3D scenes of each place with people and photo poles');
    stage.prepend(canvas);
    this.canvas = canvas;
    const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer = renderer;
    const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 3000);
    this.camera = camera;
    const controls = new OrbitControls(camera, canvas);
    controls.enableDamping = true; controls.dampingFactor = 0.08; controls.maxPolarAngle = 1.42; controls.minDistance = 3; controls.maxDistance = 90;
    controls.addEventListener('start', this.onControlsStart);
    this.controls = controls;
    // wheel and trackpad zoom of our own (three/wheelZoom.ts: OrbitControls' was far too slow on a trackpad)
    this.removeWheelZoom = attachWheelZoom(controls, camera, canvas);

    // our prop and figure catalog, one kit per engine so dispose() can free its materials
    this.kit = createSceneKit();
    this.kit.setPaletteMode('natural');
    this.map = buildMapScene(model);
    model.places.forEach((pl) => { this.places[pl.id] = buildPlaceScene(this.kit, this.mk, model, pl); });

    canvas.addEventListener('pointermove', this.onPointerMove);
    canvas.addEventListener('click', this.onClick);
    // the loop checks the size itself before each draw; this catches a change made after the frame's draw and draws
    // again at once (a resized canvas is blank until drawn), at the same moment, so no time passes
    this.resizeObserver = new ResizeObserver(() => { if (this.resize()) this.loop(this.lastNow); });
    this.resizeObserver.observe(stage);
    this.resize();
    renderer.setAnimationLoop(this.loop);
    // once the map shows: get the places ready, one after the other, in the day's order
    window.setTimeout(() => { void this.prepareAll(); }, 200);
  }

  /* ------------------------------------------------------------ getting places ready */
  private async prepareAll() {
    for (const pl of this.M.places) { if (this.disposed) return; await this.preparePlace(pl.id); }
  }

  /** Gets a place ready to show without a hitch: its poles' photos loaded and uploaded, every texture of its scene on
   *  the GPU, and its shaders compiled for the screen and for the cross-fade's render target (where three.js leaves out
   *  tone mapping, so the same materials need other shader programs), its geometry uploaded. Once per place; resolves
   *  when done. */
  preparePlace(key: string): Promise<void> {
    const S = this.places[key]; if (!S) return Promise.resolve();
    return (this.prepared[key] ??= (async () => {
      await this.prepareMap();
      await ensurePoleTextures(S, this.texLoader);
      if (this.disposed) return;
      const r = this.renderer;
      S.poles.forEach((p) => p.tex?.forEach((t) => { if (t.image) r.initTexture(t); }));
      S.scene.traverse((o) => {
        const m = (o as THREE.Mesh).material; if (!m) return;
        for (const mt of Array.isArray(m) ? m : [m]) {
          const rec = mt as unknown as Record<string, unknown>;
          for (const k of TEXTURE_KEYS) { const tex = rec[k]; if (tex instanceof THREE.Texture && tex.image) r.initTexture(tex); }
        }
      });
      await this.compileScene(S.scene);
      if (this.disposed) return;
      // one draw into the layer's target, unseen: puts its geometry on the GPU and makes its sun's shadow map
      const H = this.homeOf(key), cam = this.camera.clone(), rt = this.layerTarget(), prev = r.getRenderTarget();
      cam.position.copy(H.pos); cam.lookAt(H.target);
      r.setRenderTarget(rt); r.render(S.scene, cam); r.setRenderTarget(prev);
      // and one to the screen, into a single pixel that the frame then draws over: the first draw of a shader to the
      // screen still costs (its uniforms are looked up, the GPU sets it up for the screen's format)
      await new Promise<void>((res) => this.warmups.push(() => {
        r.setScissorTest(true); r.setScissor(0, 0, 1, 1); r.render(S.scene, cam); r.setScissorTest(false); res();
      }));
    })());
  }

  /** Waits until a place is ready (preparePlace), at most maxMs: a slow photo shows on its pole later instead. */
  placeReady(key: string, maxMs = 1500): Promise<void> {
    return Promise.race([this.preparePlace(key), new Promise<void>((res) => window.setTimeout(res, maxMs))]);
  }

  /** The map's shaders for the cross-fade's render target, and the quad that lays the layer over the new scene. */
  private prepareMap(): Promise<void> {
    return (this.prepared.map ??= (async () => {
      const q = this.layerQuadOf(), r = this.renderer;
      await this.compileScene(this.map.scene);
      if (this.disposed) return;
      await r.compileAsync(q.scene, q.cam);
      // one unseen draw of the map into the layer's target (as on the way into a place)
      const prev = r.getRenderTarget();
      r.setRenderTarget(this.layerTarget()); r.render(this.map.scene, this.camera); r.setRenderTarget(prev);
    })());
  }

  /** Compiles a scene's shaders without drawing it: for the screen, then for the layer's render target. compileAsync
   *  compiles at once and then waits for the GPU (in parallel where the browser can), so set the target only around
   *  that call. */
  private async compileScene(scene: THREE.Scene) {
    if (this.disposed) return;
    const r = this.renderer, rt = this.layerTarget();
    await r.compileAsync(scene, this.camera);
    if (this.disposed) return;
    const prev = r.getRenderTarget();
    r.setRenderTarget(rt); const p = r.compileAsync(scene, this.camera); r.setRenderTarget(prev);
    await p;
  }

  /* ------------------------------------------------------------ time of day */
  /** The playhead moved: light of every scene, avatars and route progress on the map. */
  setTime(t: number): void {
    // the walkthrough's group passes a photo taken on the way: its pin gives a short bump (the trip doesn't stop)
    if (this.follow) { const now = performance.now(); this.map.pins.forEach((w) => { if (this.t < w.ph.way!.t && t >= w.ph.way!.t) w.passed = now; }); }
    this.t = t;
    this.updateAvatars();
    this.light('map', t);
    this.M.places.forEach((pl) => this.light(pl.id, t));
  }

  private light(key: string, t: number) {
    const S = key === 'map' ? this.map : this.places[key]; if (!S) return;
    const indoor = !S.rig.outdoor && key !== 'map';
    const bg = applyLight(S.scene, S.rig, indoor, t);
    if (key === this.active) this.stage.style.background = '#' + bg.getHexString();
  }

  private updateAvatars() {
    const M = this.map, t = this.t, r = routeAt(this.M, M.legs, t), travelling = isTravelling(this.M, t);
    M.groupPos.copy(r.p); M.curLeg = travelling && r.leg >= 0 && r.leg < M.legs.length ? M.legs[r.leg] : null;
    const where = M.avatars.map((a) => personWhere(this.M, a.p, t)), n: Record<string, number> = {}, j: Record<string, number> = {};
    where.forEach((w) => { if (w?.place) n[w.place.id] = (n[w.place.id] ?? 0) + 1; });
    M.avatars.forEach((a, i) => {
      const w = where[i];
      a.s.visible = !!w; if (!w) return;
      if (w.place) {
        // at a place: in a row just under its pin's tip, the same on screen at any distance (beside the pin they
        // covered a place close by); under the place's label when that sits below the pin
        const id = w.place.id, k = j[id] = (j[id] ?? -1) + 1, under = M.markers.find((m) => m.pl.id === id)?.under ?? 0;
        a.s.position.set(w.place.map.x, 0.3, w.place.map.z);
        a.s.center.set(0.5 - (k - (n[id] - 1) / 2) * 0.86, under ? 1 + (under + 0.006) / a.s.scale.y : 1.12);
      } else { a.s.position.set(r.p.x + (i - 1) * 0.35, 0.6, r.p.z + (i % 2) * 0.25); a.s.center.set(0.5, 0.15); }
    });
    // progress along the trip
    M.legs.forEach((L, i) => {
      const [a, b] = this.M.legT[i], f = clamp((t - a) / (b - a), 0, 1);
      const col = L.dots.geometry.attributes.color as THREE.BufferAttribute;
      for (let k = 0; k < L.nDots; k++) { const c = k / (L.nDots - 1 || 1) <= f && f > 0 ? this.onColor : this.offColor; col.setXYZ(k, c.r, c.g, c.b); }
      col.needsUpdate = true;
    });
  }

  /* ------------------------------------------------------------ views */
  /** The ceremony's stage, built the first time (buildCeremony). */
  ensureCeremony(): CeremonyScene {
    if (!this.ceremony) this.ceremony = new CeremonyScene(this.kit, this.mk, this.M);
    return this.ceremony;
  }

  /** Switch the scene the stage shows: 'map', a place id or 'ceremony'. */
  setActive(key: string): void {
    this.active = key;
    const isMap = key === 'map', isCer = key === 'ceremony';
    this.controls.maxDistance = isMap ? 1400 : 160; this.controls.minDistance = 3;
    this.controls.enabled = !isCer;
    this.camera.near = isMap ? 0.6 : 0.1; this.camera.far = isMap ? 3000 : 400; this.camera.updateProjectionMatrix();
    if (isCer) {
      // the ceremony moves the camera itself; a flight still under way ends here (or whoever awaits it hangs)
      if (this.tween) { const r = this.tween.res; this.tween = null; r(); }
      this.ensureCeremony(); this.stage.style.background = CeremonyScene.background;
    } else {
      if (!isMap) void this.preparePlace(key);   // usually done long before
      this.light(key, this.t);
    }
    this.updateAvatars();
  }

  /** The ceremony's pause: the stage's animations (confetti, cheering, the camera's move) hold where they are. */
  holdCeremony(held: boolean): void { this.cerHeld = held; }
  private cerHeld = false;
  /** the ceremony stage's clock (ms): runs only while it isn't held */
  private cerClock = 0;

  /** The ceremony from the start: everyone in line, no stars (resetCeremony). */
  resetCeremony(): void { this.ensureCeremony().reset(this.camera); }

  /** The canvas the stage draws into. */
  get canvasEl(): HTMLCanvasElement { return this.canvas; }

  // tall (phone) screens: move the camera back so the same things fit across
  private fitK(base: number) { return Math.max(1, base / (this.camera.aspect || 1)); }

  private homeOf(key: string): { pos: THREE.Vector3; target: THREE.Vector3; k: number } {
    if (key === 'map') {
      const S = this.map;
      // portrait screens look from higher up (650 units on the Berlin day's 355), scaled with the day's own home distance
      const up = new THREE.Vector3(250, 600, 0).multiplyScalar(S.home.pos.distanceTo(S.home.target) / Math.hypot(300, 190));
      return this.camera.aspect < 1 ? { pos: S.home.target.clone().add(up), target: S.home.target, k: 1 } : { ...S.home, k: 1 };
    }
    const S = this.places[key], k = this.fitK(1.2);
    return { pos: S.home.target.clone().add(S.home.pos.clone().sub(S.home.target).multiplyScalar(k)), target: S.home.target, k };
  }

  /** The map from its home view, at once. */
  mapInstant(): void {
    this.fadeNear = false; this.layer = null;
    this.setActive('map'); const h = this.homeOf('map');
    this.camera.position.copy(h.pos); this.controls.target.copy(h.target);
  }

  /** On the map: fly to its home view (the whole day) from wherever the camera is. */
  flyHome(dur: number): Promise<void> {
    this.setActive('map'); const h = this.homeOf('map');
    return this.flyCamera(h.pos, h.target, dur);
  }

  /** The map, flying down to its home view from a bit higher up (after the fade). */
  mapFly(): Promise<void> {
    this.fadeNear = false;
    this.setActive('map'); const h = this.homeOf('map');
    this.camera.position.copy(h.pos).addScaledVector(new THREE.Vector3(0, 40, 40), h.pos.distanceTo(h.target) / Math.hypot(300, 190)); this.controls.target.copy(h.target);
    return this.flyCamera(h.pos, h.target, RULES.showMapFlyMs);
  }

  /** Where the map camera ends its dive into a place: close above the place's real spot, looking from the direction
   *  dir (default: the place scene's home view, so the scene opens from the same side). */
  private diveView(placeId: string, dir?: THREE.Vector3): { target: THREE.Vector3; dir: THREE.Vector3 } {
    const pl = this.M.places.find((p) => p.id === placeId)!, H = this.homeOf(placeId);
    const d = (dir ?? H.pos.clone().sub(H.target)).clone().normalize();
    // keep the view between DIVE_ELEV: never flat along the streets, never straight down
    const flat = Math.hypot(d.x, d.z) || 1, el = clamp(Math.asin(clamp(d.y, -1, 1)), DIVE_ELEV[0], DIVE_ELEV[1]);
    d.set(d.x / flat * Math.cos(el), Math.sin(el), d.z / flat * Math.cos(el));
    return { target: new THREE.Vector3(pl.map.x, 0, pl.map.z), dir: d };
  }

  /** On the map: dive down to a place's real spot, until its streets and buildings fill the view (the pins, labels
   *  and avatars fade out on the way down). */
  flyToPlace(placeId: string): Promise<void> {
    const v = this.diveView(placeId);
    const p = this.zoomCamera(v.target, v.dir, DIVE_DIST, RULES.enterPlaceFlyMs, inThenLinear);
    this.fadeNear = true;
    return p;
  }

  /** After the dive: the map cross-fades into the place's scene, which keeps zooming in from the same side. */
  enterFromMap(placeId: string): Promise<void> {
    this.beginLayer(0.65, outQuad);   // the map keeps diving, slowing down as it fades (not much closer: tall buildings)
    return this.placeFly(placeId, false);
  }

  /** Leave a place: its scene cross-fades into the map, seen close above the place from the side the camera looked
   *  from in the scene. Then the map camera rises to its home view (the whole day), or with tripT (the walkthrough)
   *  only to where the trip's camera follows the group at that time, close above the place, so the
   *  trip starts from there. */
  leaveToMap(tripT?: number): Promise<void> {
    const from = this.active;
    if (!this.places[from]) { if (tripT === undefined) return this.mapFly(); this.setActive('map'); return this.flyToRoute(tripT, true); }
    const v = this.diveView(from, this.camera.position.clone().sub(this.controls.target));
    this.beginLayer(2.2, inQuad);   // the place pulls back, faster and faster as it fades
    this.setActive('map');
    this.camera.position.copy(v.target).addScaledVector(v.dir, DIVE_DIST); this.controls.target.copy(v.target);
    const h = tripT === undefined ? this.homeOf('map') : this.followView(tripT), off = h.pos.clone().sub(h.target);
    // eased in and out: the close view of the place's streets shows while the place fades, then the camera rises
    const p = this.zoomCamera(h.target, off.clone().normalize(), off.length(), RULES.showMapFlyMs);
    this.fadeNear = true;
    return p;
  }

  /** Where the trip's camera is when it follows the group at t (the render loop's follow, settled). */
  private followView(t: number): { pos: THREE.Vector3; target: THREE.Vector3 } {
    const r = routeAt(this.M, this.map.legs, t), leg = isTravelling(this.M, t) && r.leg >= 0 && r.leg < this.map.legs.length ? this.map.legs[r.leg] : null;
    return { pos: r.p.clone().add(followOffset(leg)), target: r.p };
  }

  /** Open a place: from farther out on its home view's line, zooming in to it. */
  placeFly(placeId: string, quick: boolean): Promise<void> {
    this.setActive(placeId); const H = this.homeOf(placeId), off = H.pos.clone().sub(H.target);
    this.camera.position.copy(H.target).addScaledVector(off, PLACE_FROM_K); this.controls.target.copy(H.target);
    return this.zoomCamera(H.target, off.clone().normalize(), off.length(), quick ? 1100 : RULES.enterPlaceFlyMs, outCubic);
  }

  /** In a place: show a pole and what it photographed together, from the side and above, never from behind the pole. */
  flyToPhoto(ph: PPhoto): Promise<void> {
    const look = new THREE.Vector3(...ph.look), cam = new THREE.Vector3(...ph.cam);
    const mid = cam.clone().lerp(look, 0.45); mid.y = 0.8;
    const dir = cam.clone().sub(look).setY(0).normalize();
    const perp = new THREE.Vector3(-dir.z, 0, dir.x); if (perp.z < 0) perp.negate();
    const off = dir.multiplyScalar(0.55).add(perp.multiplyScalar(0.85)).normalize();
    const span = Math.max(6, cam.distanceTo(look));
    const pos = mid.clone().add(off.multiplyScalar(span * 0.9 + 4)); pos.y = span * 0.55 + 4.5;
    pos.sub(mid).multiplyScalar(this.fitK(1.0)).add(mid);
    return this.flyCamera(pos, mid, RULES.photoFlyMs);
  }

  /** On the map: dive down to where the group is on the route at t; follow: to the trip camera's view there. */
  flyToRoute(t: number, follow = false, dur: number = RULES.tripFlyInMs): Promise<void> {
    if (follow) { const v = this.followView(t); return this.flyCamera(v.pos, v.target, dur); }
    const s = routeAt(this.M, this.map.legs, t).p;
    return this.flyCamera(s.clone().add(new THREE.Vector3(0, 14, 16)), s.clone(), RULES.tripFlyInMs);
  }

  /** Camera flight; resolves when it lands, or when another flight replaces it. */
  flyCamera(pos: THREE.Vector3, target: THREE.Vector3, dur: number, zoom?: Tween['zoom'], curve?: Tween['curve']): Promise<void> {
    this.fadeNear = false;
    return new Promise((res) => {
      const c = this.camera, ctl = this.controls;
      if (this.tween) this.tween.res();   // a replaced flight still resolves, or whoever awaits it hangs (play right after a timeline click)
      this.tween = { p0: c.position.clone(), p1: pos.clone(), t0: ctl.target.clone(), t1: target.clone(), start: performance.now(), dur: reduceMotion() ? 1 : dur, res, zoom, curve };
      ctl.enabled = false;
    });
  }

  /** A zoom: the camera ends at dist from target, looking from dir (a unit vector); see Tween.zoom. */
  zoomCamera(target: THREE.Vector3, dir: THREE.Vector3, dist: number, dur: number, curve?: Tween['curve']): Promise<void> {
    const off = this.camera.position.clone().sub(this.controls.target);
    const zoom = { d0: Math.max(0.01, off.length()), d1: dist, s0: new THREE.Spherical().setFromVector3(off), s1: new THREE.Spherical().setFromVector3(dir) };
    if (zoom.s1.theta - zoom.s0.theta > Math.PI) zoom.s1.theta -= 2 * Math.PI;   // turn the short way round
    else if (zoom.s0.theta - zoom.s1.theta > Math.PI) zoom.s1.theta += 2 * Math.PI;
    return this.flyCamera(target.clone().addScaledVector(dir, dist), target, dur, zoom, curve);
  }

  /* ------------------------------------------------------------ cross-fade */
  /** Keep the scene shown now as the layer that fades out over the next one (RULES.revealFadeMs). Its camera keeps
   *  moving along its line of sight: zoomK < 1 on in, > 1 back out (the share of the distance left after the fade). */
  private beginLayer(zoomK: number, curve: (f: number) => number) {
    if (this.active === 'ceremony' || reduceMotion()) { this.layer = null; return; }
    const S = this.active === 'map' ? this.map : this.places[this.active];
    const cam = this.camera.clone(), target = this.controls.target.clone(), off = cam.position.clone().sub(target);
    this.layer = { key: this.active, scene: S.scene, cam, target, dir: off.clone().normalize(), d0: off.length(), zoomK, curve, start: performance.now(), dur: RULES.revealFadeMs };
  }

  // The layer is drawn without its background (alpha 0 there) into a half-float target, so the quad can apply the same
  // tone mapping as a direct render to its content, and put the layer's background colour back untouched.
  private drawLayer(now: number) {
    const L = this.layer!, f = (now - L.start) / L.dur;
    if (f >= 1) { this.layer = null; return; }
    const r = this.renderer;
    L.cam.position.copy(L.target).addScaledVector(L.dir, L.d0 * Math.pow(L.zoomK, L.curve(f)));
    L.cam.aspect = this.camera.aspect; L.cam.updateProjectionMatrix(); L.cam.lookAt(L.target);
    const rt = this.layerTarget(), quad = this.layerQuadOf();
    const bg = L.scene.background as THREE.Color | null, clearCol = r.getClearColor(new THREE.Color()), clearA = r.getClearAlpha();
    L.scene.background = null; r.setClearColor(0x000000, 0);
    r.setRenderTarget(rt); r.clear(); r.render(L.scene, L.cam); r.setRenderTarget(null);
    L.scene.background = bg; r.setClearColor(clearCol, clearA);
    const u = quad.mat.uniforms;
    u.tex.value = rt.texture; u.opacity.value = 1 - ease(f);
    (u.bg.value as THREE.Color).copy(bg ?? new THREE.Color('#ffffff')).convertLinearToSRGB();
    r.autoClear = false; r.render(quad.scene, quad.cam); r.autoClear = true;
  }

  /** The layer's render target, the size of the drawing buffer (made on first use). */
  private layerTarget(): THREE.WebGLRenderTarget {
    const size = this.renderer.getDrawingBufferSize(new THREE.Vector2());
    if (!this.layerRT) this.layerRT = new THREE.WebGLRenderTarget(size.x, size.y, { type: THREE.HalfFloatType, samples: 4 });
    else if (this.layerRT.width !== size.x || this.layerRT.height !== size.y) this.layerRT.setSize(size.x, size.y);
    return this.layerRT;
  }

  private layerQuadOf(): NonNullable<PlayerEngine['layerQuad']> {
    if (!this.layerQuad) {
      const mat = new THREE.ShaderMaterial({
        uniforms: { tex: { value: null }, bg: { value: new THREE.Color() }, opacity: { value: 1 } },
        vertexShader: 'varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }',
        fragmentShader: `uniform sampler2D tex; uniform vec3 bg; uniform float opacity; varying vec2 vUv;
          void main() {
            vec4 c = texture2D(tex, vUv);
            gl_FragColor = vec4(c.a > 0.0 ? c.rgb / c.a : vec3(0.0), 1.0);
            #include <tonemapping_fragment>
            #include <colorspace_fragment>
            gl_FragColor = vec4(mix(bg, gl_FragColor.rgb, clamp(c.a, 0.0, 1.0)), opacity);
          }`,
        transparent: true, depthTest: false, depthWrite: false,
      });
      const scene = new THREE.Scene(); scene.add(new THREE.Mesh(new THREE.PlaneGeometry(2, 2), mat));
      this.layerQuad = { scene, cam: new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1), mat };
    }
    return this.layerQuad;
  }

  get flying(): boolean { return !!this.tween; }

  /** Orbit controls on or off. They stay off during a flight, unless force (pause turns them on at once). */
  setControlsEnabled(on: boolean, force = false): void { this.controls.enabled = on && (force || !this.tween) && this.active !== 'ceremony'; }

  /** The photo taken on the way that is open in the panel: its pin pops and stays larger (null: none). */
  popWayPhoto(id: string | null): void {
    const now = performance.now();
    this.map.pins.forEach((w) => { const on = w.ph.id === id; if (on && !w.on) w.since = now; w.on = on; });
  }

  /** The pole whose photo is open grows and glows (null: none). */
  highlightPole(pole: PPole | null): void {
    Object.values(this.places).forEach((S) => S.poles.forEach((p) => { const on = !!pole && p.po === pole; p.fm.emissiveIntensity = on ? 0.8 : 0.15; p.hl = on; }));
  }

  /* ------------------------------------------------------------ picking */
  private pick(e: PointerEvent | MouseEvent): { pole?: number; place?: string; way?: PPhoto } | null {
    if (this.active === 'ceremony') return null;
    const r = this.canvas.getBoundingClientRect();
    this.pointer.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    this.raycaster.setFromCamera(this.pointer, this.camera);
    const objs = this.active === 'map' ? this.map.markers.flatMap((m) => m.parts.filter((o) => o.visible)) : this.places[this.active].poles.map((p) => p.g);
    if (this.active === 'map') {
      // the photo pins are drawn over everything, so they win over the places behind them; not while they are faint
      // (seen from far away), or they'd catch clicks meant for a place's label
      const pin = this.raycaster.intersectObjects(this.map.pins.filter((w) => w.pin.visible && (w.pin.material as THREE.SpriteMaterial).opacity > 0.4).map((w) => w.pin), false)[0];
      if (pin) return { way: this.map.pins.find((w) => w.pin === pin.object)!.ph };
    }
    const hits = this.raycaster.intersectObjects(objs, true);
    for (const h of hits) { if (h.object.userData.pole !== undefined) return { pole: h.object.userData.pole }; if (h.object.userData.place) return { place: h.object.userData.place }; }
    return null;
  }

  private onPointerMove = (e: PointerEvent) => {
    if (this.tween) return;
    const h = this.pick(e);
    this.canvas.style.cursor = h ? 'pointer' : 'grab';
    if (!h) { this.events.onHover?.(null); return; }
    const r = this.stage.getBoundingClientRect();
    let text: string;
    if (h.way) text = h.way.caption || 'Photo by ' + (this.M.P[h.way.by]?.name ?? h.way.by) + ' · ' + h.way.t;
    else if (h.pole !== undefined) { const po = this.places[this.active].pl.poles[h.pole]; text = 'Pole ' + (h.pole + 1) + ' · ' + po.title + ' · ' + po.photos.length + ' photos'; }
    else { const pl = this.M.places.find((p) => p.id === h.place)!; text = 'Go to ' + pl.name; }
    this.events.onHover?.({ text, x: e.clientX - r.left, y: e.clientY - r.top });
  };

  private onClick = (e: MouseEvent) => {
    if (this.tween) return;
    const h = this.pick(e); if (!h) return;
    this.events.onHover?.(null);
    if (h.way) this.events.onWayPhotoClick?.(h.way);
    else if (h.pole !== undefined) this.events.onPoleClick?.(this.places[this.active].pl.poles[h.pole]);
    else if (h.place) this.events.onPlaceClick?.(h.place);
  };

  private onControlsStart = () => { this.fadeNear = false; this.events.onUserMove?.(); };

  /* ------------------------------------------------------------ render loop */
  /** Fits the canvas to the stage; false when its size hasn't changed (setting a canvas's size clears it, even to the
   *  same size). Called before each draw, so while the photo panel slides in and the stage narrows, every frame is drawn
   *  at the stage's size of that frame: the scene glides to its new framing, no stretched or blank frames. */
  private resize(): boolean {
    if (this.disposed) return false;
    const w = this.stage.clientWidth, h = this.stage.clientHeight; if (!w || !h) return false;
    if (w === this.size[0] && h === this.size[1]) return false;
    this.size = [w, h];
    this.renderer.setSize(w, h, false); this.camera.aspect = w / h; this.camera.updateProjectionMatrix();
    // the map's labels go where they don't overlap at the opening view, which depends on the screen's shape
    const H = this.homeOf('map'), cam = this.camera.clone();
    cam.position.copy(H.pos); cam.lookAt(H.target); cam.updateMatrixWorld(); placeLabels(this.map, cam, HUD_TOP_PX / h, SUBTITLE_PX / h);
    return true;
  }

  private loop = (now: number) => {
    const gap = now - this.lastNow, dt = Math.min(0.05, gap / 1000); this.lastNow = now;
    this.resize();
    // a long frame (a hitch, a hidden tab) pauses the flight and the cross-fade instead of jumping them ahead
    if (gap > STALL_MS) { const k = gap - 1000 / 60; if (this.tween) this.tween.start += k; if (this.layer) this.layer.start += k; }
    this.warmups.shift()?.();
    if (this.active === 'ceremony' && this.ceremony) {
      // paused: no frame, so everything on the stage holds; its clock skips the time (a long frame counts as one)
      if (!this.cerHeld) { this.cerClock += gap > STALL_MS ? 1000 / 60 : gap; this.ceremony.frame(this.cerClock, dt, this.camera, (b) => this.fitK(b)); }
      this.renderer.render(this.ceremony.scene, this.camera);
      this.onFrame?.(this.canvas);
      return;
    }
    const S = this.active === 'map' ? this.map : this.places[this.active];
    const tw = this.tween, camera = this.camera, controls = this.controls;
    if (tw) {
      const f = Math.min(1, (now - tw.start) / tw.dur), e = (tw.curve ?? ease)(f), z = tw.zoom;
      if (z) {
        const d = z.d0 * Math.pow(z.d1 / z.d0, e), k = Math.abs(z.d0 - z.d1) > 1e-3 ? (d - z.d1) / (z.d0 - z.d1) : 1 - e;
        controls.target.copy(tw.t1).addScaledVector(this.tmpV.subVectors(tw.t0, tw.t1), k);
        const sp = new THREE.Spherical(d, z.s0.phi + (z.s1.phi - z.s0.phi) * e, z.s0.theta + (z.s1.theta - z.s0.theta) * e);
        camera.position.setFromSpherical(sp).add(controls.target);
      } else {
        camera.position.lerpVectors(tw.p0, tw.p1, e); camera.position.y += Math.sin(Math.PI * e) * Math.min(this.active === 'map' ? 30 : 3, tw.p0.distanceTo(tw.p1) * 0.12);
        controls.target.lerpVectors(tw.t0, tw.t1, e);
      }
      if (f >= 1) { this.tween = null; controls.enabled = true; tw.res(); }
    } else if (this.active === 'map' && this.follow) {
      // follow the group along the route, from higher up on long routes
      const M = this.map, far = !!M.curLeg && M.curLeg.m > RULES.followFarOverM;
      this.camGoal.copy(M.groupPos).add(followOffset(M.curLeg));
      camera.position.lerp(this.camGoal, far ? 0.1 : 0.07); controls.target.lerp(M.groupPos, far ? 0.25 : 0.16);
    } else if (this.playing && !reduceMotion()) {
      this.camPos.copy(camera.position).sub(controls.target).applyAxisAngle(UP, 0.0007);
      camera.position.copy(controls.target).add(this.camPos);
    }
    controls.update();
    // the sun and its shadow box follow what you look at
    if (S.rig.off) { S.rig.sun.position.copy(controls.target).add(S.rig.off); S.rig.sun.target.position.copy(controls.target); }
    if (this.active === 'map') this.animateOverlays(now);
    if ('poles' in S) {
      const still = reduceMotion();
      S.poles.forEach((p) => {
        p.frame.rotation.y = Math.atan2(camera.position.x - p.g.position.x, camera.position.z - p.g.position.z);
        p.frame.scale.setScalar((p.hl ? 1.3 : 1) * Math.min(1.7, this.fitK(1.2)));
        if (!still) p.frame.position.y = 2.4 + Math.sin(now / 600 + p.phase * 5) * 0.05;
        // slideshow: each photo for poleSlideMs, then a short cross-fade to the next; waits until all have loaded
        if (p.tex && p.tex.length > 1 && p.tex.every((t) => t.image)) {
          const c = now / RULES.poleSlideMs + p.phase, i = Math.floor(c) % p.tex.length, f = c - Math.floor(c);
          if (p.matA.map !== p.tex[i]) p.matA.map = p.tex[i];
          p.matB.map = p.tex[(i + 1) % p.tex.length];
          p.matB.opacity = still ? 0 : clamp((f - 0.82) / 0.18, 0, 1);
        }
      });
    }
    this.renderer.render(S.scene, camera);
    if (this.layer) this.drawLayer(now);
    this.onFrame?.(this.canvas);
  };

  // On a dive into a place or the rise out of it, everything drawn over the map (place pins, rings and labels, avatars,
  // photo pins) fades out close down, so the last view before a place opens is the map's own buildings.
  // Photos on the way: the pin of the open photo bounces up and stays a bit larger, over the avatars; a pin the group
  // passes in the walkthrough gives a short bump. Seen from far away (the whole day), the pins fade out: they'd only
  // clutter the place labels.
  private animateOverlays(now: number) {
    const still = reduceMotion();
    const ov = this.fadeNear ? clamp((this.camera.position.distanceTo(this.controls.target) - OVERLAY_FADE[0]) / (OVERLAY_FADE[1] - OVERLAY_FADE[0]), 0, 1) : 1;
    const show = (o: THREE.Object3D, a: number) => { o.visible = a > 0.01; ((o as THREE.Mesh).material as THREE.Material).opacity = a; };
    this.map.markers.forEach((m) => { show(m.pin, ov); show(m.lbl, ov); show(m.badge, ov); show(m.ring, ov * RING_OPACITY); });
    this.map.avatars.forEach((a) => { (a.s.material as THREE.SpriteMaterial).opacity = ov; });
    this.map.pins.forEach((w) => {
      const near = ov * (w.on ? 1 : clamp((PIN_FADE_FAR - this.camera.position.distanceTo(w.pin.position)) / (PIN_FADE_FAR - PIN_FADE_NEAR), 0, 1));
      w.pin.visible = near > 0.01; (w.pin.material as THREE.SpriteMaterial).opacity = near;
      const f = still ? 1 : clamp((now - w.since) / RULES.wayPopMs, 0, 1), fp = (now - w.passed) / RULES.wayPopMs;
      const k = w.on ? 1 + 0.35 * ease(f) + (still ? 0 : 0.3 * Math.sin(Math.PI * f)) : 1 + (still || fp < 0 || fp > 1 ? 0 : 0.35 * Math.sin(Math.PI * fp));
      w.pin.scale.set(w.pinScale.x * k, w.pinScale.y * k, 1); w.pin.renderOrder = w.on || k > 1 ? 13 : 11;
    });
  }

  /* ------------------------------------------------------------ dispose */
  /** Stops the loop and frees the renderer, every scene's geometries, materials and textures, listeners and the canvas. */
  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.renderer.setAnimationLoop(null);
    if (this.tween) { const r = this.tween.res; this.tween = null; r(); }
    this.resizeObserver.disconnect();
    this.removeWheelZoom();
    this.canvas.removeEventListener('pointermove', this.onPointerMove);
    this.canvas.removeEventListener('click', this.onClick);
    this.controls.removeEventListener('start', this.onControlsStart);
    this.controls.dispose();

    const geometries = new Set<THREE.BufferGeometry>();
    const materials = new Set<THREE.Material>();
    const textures = new Set<THREE.Texture>();
    this.onFrame = null;
    const scenes = [this.map.scene, ...Object.values(this.places).map((S) => S.scene), ...(this.ceremony ? [this.ceremony.scene] : [])];
    for (const scene of scenes) {
      scene.traverse((o) => {
        const m = o as THREE.Mesh;
        if (m.isMesh || (o as THREE.Points).isPoints || (o as THREE.Sprite).isSprite) {
          if (m.geometry) geometries.add(m.geometry);
          const mats = Array.isArray(m.material) ? m.material : [m.material];
          for (const mt of mats) if (mt) materials.add(mt);
          if ((m as THREE.InstancedMesh).isInstancedMesh) (m as THREE.InstancedMesh).dispose();
        }
      });
    }
    Object.values(this.places).forEach((S) => S.poles.forEach((p) => (p.tex || []).forEach((t) => textures.add(t))));
    for (const mt of Object.values(this.kit.MAT)) materials.add(mt);
    for (const g of geometries) g.dispose();
    for (const mt of materials) {
      const rec = mt as unknown as Record<string, unknown>;
      for (const k of TEXTURE_KEYS) { const tex = rec[k]; if (tex instanceof THREE.Texture) textures.add(tex); }
      mt.dispose();
    }
    for (const t of textures) t.dispose();
    this.mk.dispose();
    this.layer = null; this.layerRT?.dispose();
    if (this.layerQuad) { this.layerQuad.mat.dispose(); this.layerQuad.scene.traverse((o) => { if ((o as THREE.Mesh).isMesh) (o as THREE.Mesh).geometry.dispose(); }); }
    scenes.forEach((s) => s.clear());

    this.renderer.dispose();
    this.renderer.forceContextLoss();
    this.canvas.remove();
    this.stage.style.background = '';
  }
}
