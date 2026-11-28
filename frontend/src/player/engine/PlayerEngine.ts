// The player's three.js side: renderer, camera, orbit controls, the map and place scenes, camera flights, picking and
// the render loop. Plain TypeScript, owned by the Player screen through a ref; dispose() frees everything.
// The walkthrough and everything on top of the stage (HUD, subtitle, photo panel, timeline) live outside, in
// ../controller.ts and the React components; they drive the engine through the methods below and hear back from it
// through EngineEvents.
//
// The award ceremony's stage is ./ceremonyScene.ts: built on first use, shown as the scene 'ceremony'.
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { createSceneKit, type SceneKit } from '../../three/sceneKit.ts';
import { isTravelling, personWhere, type EpisodeModel, type PPhoto, type PPole } from '../episode.ts';
import { RULES } from '../rules.ts';
import { clamp, ease, reduceMotion } from '../util.ts';
import { applyLight } from './lights.ts';
import { buildMapScene, routeAt, type MapScene } from './mapScene.ts';
import { buildPlaceScene, ensurePoleTextures, type PlaceScene } from './placeScene.ts';
import { CeremonyScene } from './ceremonyScene.ts';
import { MeshKit } from './textures.ts';

export interface EngineEvents {
  /** a place tile on the map was clicked */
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

interface Tween { p0: THREE.Vector3; p1: THREE.Vector3; t0: THREE.Vector3; t1: THREE.Vector3; start: number; dur: number; res: () => void }

const TEXTURE_KEYS = ['map', 'alphaMap', 'emissiveMap', 'normalMap', 'roughnessMap', 'metalnessMap', 'aoMap'] as const;
const FOLLOW_NEAR = new THREE.Vector3(0, 13, 15), FOLLOW_FAR = new THREE.Vector3(0, 48, 54);
const UP = new THREE.Vector3(0, 1, 0);
/** photos on the way show on the map from this close (map units of 50 m), fading out until PIN_FADE_FAR */
const PIN_FADE_NEAR = 60, PIN_FADE_FAR = 100;

export class PlayerEngine {
  /** 'map', a place id or 'ceremony' */
  active = 'map';
  /** the award ceremony's stage, once it has been opened */
  ceremony: CeremonyScene | null = null;
  /** called after each frame is drawn, with the canvas (the video export draws it into its own canvas) */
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
  private readonly camPos = new THREE.Vector3();
  private readonly camGoal = new THREE.Vector3();
  private readonly onColor = new THREE.Color('#7a5ce6');
  private readonly offColor = new THREE.Color('#bcaef0');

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

    // our prop and figure catalog, one kit per engine so dispose() can free its materials
    this.kit = createSceneKit();
    this.kit.setPaletteMode('natural');
    this.map = buildMapScene(this.kit, this.mk, model);
    model.places.forEach((pl) => { this.places[pl.id] = buildPlaceScene(this.kit, this.mk, model, pl); });

    canvas.addEventListener('pointermove', this.onPointerMove);
    canvas.addEventListener('click', this.onClick);
    this.resizeObserver = new ResizeObserver(() => this.resize());
    this.resizeObserver.observe(stage);
    this.resize();
    renderer.setAnimationLoop(this.loop);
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
    M.avatars.forEach((a, i) => {
      const w = personWhere(this.M, a.p, t);
      a.s.visible = !!w; if (!w) return;
      if (w.place) a.s.position.set(w.place.map.x - 1.6 + i * 1.05, 0.6, w.place.map.z + 4.2);
      else a.s.position.set(r.p.x + (i - 1) * 0.35, 0.6, r.p.z + (i % 2) * 0.25);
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
      if (!isMap) ensurePoleTextures(this.places[key], this.texLoader);
      this.light(key, this.t);
    }
    this.updateAvatars();
  }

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
    this.setActive('map'); const h = this.homeOf('map');
    this.camera.position.copy(h.pos); this.controls.target.copy(h.target);
  }

  /** The map, flying down to its home view from a bit higher up (after the fade). */
  mapFly(): Promise<void> {
    this.setActive('map'); const h = this.homeOf('map');
    this.camera.position.copy(h.pos).addScaledVector(new THREE.Vector3(0, 40, 40), h.pos.distanceTo(h.target) / Math.hypot(300, 190)); this.controls.target.copy(h.target);
    return this.flyCamera(h.pos, h.target, RULES.showMapFlyMs);
  }

  /** On the map: fly down to a place's tile. */
  flyToTile(placeId: string): Promise<void> {
    const pl = this.map.tiles.find((t) => t.pl.id === placeId)!.pl;
    return this.flyCamera(new THREE.Vector3(pl.map.x + 1.5, 6.5, pl.map.z + 8), new THREE.Vector3(pl.map.x, 0.4, pl.map.z), RULES.enterPlaceFlyMs);
  }

  /** Open a place (after the fade): from high above down to its home view. */
  placeFly(placeId: string, quick: boolean): Promise<void> {
    this.setActive(placeId); const S = this.places[placeId], H = this.homeOf(placeId);
    this.camera.position.set(H.pos.x * 0.5, S.big * 1.9 * H.k, H.pos.z * 0.6); this.controls.target.copy(H.target);
    return this.flyCamera(H.pos, H.target, quick ? 1100 : RULES.enterPlaceFlyMs);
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

  /** On the map: dive down to where the group is on the route at t. */
  flyToRoute(t: number): Promise<void> {
    const s = routeAt(this.M, this.map.legs, t).p;
    return this.flyCamera(s.clone().add(new THREE.Vector3(0, 14, 16)), s.clone(), RULES.tripFlyInMs);
  }

  /** Camera flight; resolves when it lands, or when another flight replaces it. */
  flyCamera(pos: THREE.Vector3, target: THREE.Vector3, dur: number): Promise<void> {
    return new Promise((res) => {
      const c = this.camera, ctl = this.controls;
      if (this.tween) this.tween.res();   // a replaced flight still resolves, or whoever awaits it hangs (play right after a timeline click)
      this.tween = { p0: c.position.clone(), p1: pos.clone(), t0: ctl.target.clone(), t1: target.clone(), start: performance.now(), dur: reduceMotion() ? 1 : dur, res };
      ctl.enabled = false;
    });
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
    const objs = this.active === 'map' ? this.map.tiles.flatMap((t) => [t.group, t.plinth]) : this.places[this.active].poles.map((p) => p.g);
    if (this.active === 'map') {
      // the pins are drawn over everything, so they win over the tiles behind them
      const pin = this.raycaster.intersectObjects(this.map.pins.filter((w) => w.pin.visible).map((w) => w.pin), false)[0];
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

  private onControlsStart = () => { this.events.onUserMove?.(); };

  /* ------------------------------------------------------------ render loop */
  private resize() {
    if (this.disposed) return;
    const w = this.stage.clientWidth, h = this.stage.clientHeight; if (!w || !h) return;
    this.renderer.setSize(w, h, false); this.camera.aspect = w / h; this.camera.updateProjectionMatrix();
  }

  private loop = (now: number) => {
    const dt = Math.min(0.05, (now - this.lastNow) / 1000); this.lastNow = now;
    if (this.active === 'ceremony' && this.ceremony) {
      this.ceremony.frame(now, dt, this.camera, (b) => this.fitK(b));
      this.renderer.render(this.ceremony.scene, this.camera);
      this.onFrame?.(this.canvas);
      return;
    }
    const S = this.active === 'map' ? this.map : this.places[this.active];
    const tw = this.tween, camera = this.camera, controls = this.controls;
    if (tw) {
      const f = Math.min(1, (now - tw.start) / tw.dur), e = ease(f);
      camera.position.lerpVectors(tw.p0, tw.p1, e); camera.position.y += Math.sin(Math.PI * e) * Math.min(this.active === 'map' ? 30 : 3, tw.p0.distanceTo(tw.p1) * 0.12);
      controls.target.lerpVectors(tw.t0, tw.t1, e);
      if (f >= 1) { this.tween = null; controls.enabled = true; tw.res(); }
    } else if (this.active === 'map' && this.follow) {
      // follow the group along the route, from higher up on long routes
      const M = this.map, far = !!M.curLeg && M.curLeg.m > RULES.followFarOverM;
      this.camGoal.copy(M.groupPos).add(far ? FOLLOW_FAR : FOLLOW_NEAR);
      camera.position.lerp(this.camGoal, far ? 0.1 : 0.07); controls.target.lerp(M.groupPos, far ? 0.25 : 0.16);
    } else if (this.playing && !reduceMotion()) {
      this.camPos.copy(camera.position).sub(controls.target).applyAxisAngle(UP, 0.0007);
      camera.position.copy(controls.target).add(this.camPos);
    }
    controls.update();
    // the sun and its shadow box follow what you look at
    if (S.rig.off) { S.rig.sun.position.copy(controls.target).add(S.rig.off); S.rig.sun.target.position.copy(controls.target); }
    if (this.active === 'map') this.animatePins(now);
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
    this.onFrame?.(this.canvas);
  };

  // photos on the way: the pin of the open photo bounces up and stays a bit larger, over the avatars; a pin the group
  // passes in the walkthrough gives a short bump. Seen from far away (the whole day), the pins fade out: they'd only
  // clutter the place labels.
  private animatePins(now: number) {
    const still = reduceMotion();
    this.map.pins.forEach((w) => {
      const near = w.on ? 1 : clamp((PIN_FADE_FAR - this.camera.position.distanceTo(w.pin.position)) / (PIN_FADE_FAR - PIN_FADE_NEAR), 0, 1);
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
    scenes.forEach((s) => s.clear());

    this.renderer.dispose();
    this.renderer.forceContextLoss();
    this.canvas.remove();
    this.stage.style.background = '';
  }
}
