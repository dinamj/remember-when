// One place as a turntable diorama: renderer, lights, camera, orbit controls, HTML name tags, resize and the
// render loop. Plain three.js; a React component owns it through a ref
// and calls dispose() on unmount.
//
// It sizes to its container (a ResizeObserver) instead of the window, the palette
// mode and auto-orbit are set by the owner (the page's buttons live in React), and dispose() frees everything.
// The loop pauses while the tab is hidden or the container is off screen. `ambient` makes a background diorama
// (the landing page): no controls, cheaper drawing for phones. `lite` is the cheaper drawing with the controls on
// (the Build screen's example to play with).
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { CSS2DRenderer } from 'three/examples/jsm/renderers/CSS2DRenderer.js';
import { createSceneKit, type BuiltScene, type SceneKit, type SceneLayout, type Venue } from './sceneKit.ts';
import type { PaletteMode } from './scenePalettes.ts';
import { attachWheelZoom } from './wheelZoom.ts';
import { lerp } from '../player/util.ts';
import { dayLight } from './timeOfDay.ts';

export interface SceneViewOptions {
  /** colour mode right after the build */
  palette?: PaletteMode;
  /** called when auto-orbit turns on or off (the button, or reduced motion turning it off) */
  onOrbitChange?: (on: boolean) => void;
  /** a background diorama that only turns: no drag or zoom (touches scroll the page), pixel ratio at most 1.5,
   *  30 frames a second, shadows drawn once (light and scene stand still, only the camera moves) */
  ambient?: boolean;
  /** cheaper drawing with drag and zoom kept: pixel ratio at most 1.5, shadows drawn once (only the camera moves).
   *  `ambient` implies it. */
  lite?: boolean;
  /** outdoor light of the late afternoon: a lower, warmer sun from the side and a warmer sky fill (the Build
   *  screen's example). Indoor places ignore it. */
  lateDay?: boolean;
  /** also move the scene sideways (right-drag, shift-drag or two fingers), kept within the plinth (the preview
   *  dioramas) */
  pan?: boolean;
}

const AMBIENT_FRAME_MS = 1000 / 30;

// three.js resources a mesh can hold, for dispose()
const TEXTURE_KEYS = ['map', 'alphaMap', 'emissiveMap', 'normalMap', 'roughnessMap', 'metalnessMap', 'aoMap'] as const;

export class SceneView {
  private removeWheelZoom?: () => void;
  readonly kit: SceneKit;
  readonly built: BuiltScene;
  readonly venue: Venue;
  readonly indoor: boolean;

  private readonly container: HTMLElement;
  private readonly labelsEl: HTMLDivElement;
  private readonly renderer: THREE.WebGLRenderer;
  private readonly labelRenderer: CSS2DRenderer;
  private readonly scene = new THREE.Scene();
  private readonly camera: THREE.PerspectiveCamera;
  private readonly controls: OrbitControls;
  private readonly hemi: THREE.HemisphereLight;
  private readonly key: THREE.DirectionalLight;
  private readonly lite: boolean;
  /** the night's own lights (previews only): warm glows at the grill or fire, the lamps and the group, off by day */
  private readonly nightLights: { light: THREE.PointLight; max: number }[] = [];
  private readonly glowMats: { mat: THREE.MeshStandardMaterial; day: number; night: number }[] = [];
  private readonly clock = new THREE.Clock();
  private readonly reduceMQ = window.matchMedia('(prefers-reduced-motion: reduce)');
  private readonly resizeObserver: ResizeObserver;
  private readonly onOrbitChange?: (on: boolean) => void;
  private reducedMotion: boolean;
  private orbitOn: boolean;
  private idleTimer = 0;
  private t = 0;
  private disposed = false;
  private readonly ambient: boolean;
  private readonly maxPixelRatio: number;
  private readonly intersection: IntersectionObserver;
  private inView = true;
  private running = false;
  private lastFrame = -Infinity;
  /** how far the orbit target may be moved from the plinth's centre (pan) */
  private readonly panLimit: number;
  private readonly panOffset = new THREE.Vector3();

  constructor(container: HTMLElement, layout: SceneLayout, opts: SceneViewOptions = {}) {
    this.container = container;
    this.onOrbitChange = opts.onOrbitChange;
    this.ambient = !!opts.ambient;
    const lite = this.ambient || !!opts.lite;
    this.maxPixelRatio = lite ? 1.5 : 2;
    this.reducedMotion = this.reduceMQ.matches;
    const VENUE: Venue = layout.venue && typeof layout.venue === 'object' ? layout.venue : { kind: layout.venue || 'venue', indoor: true, ground: 'floor' };
    const INDOOR = VENUE.indoor !== false;
    this.venue = VENUE;
    this.indoor = INDOOR;
    const { w, h } = this.size();

    /* ---------------------------------------------------------------- setup */
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, this.maxPixelRatio));
    renderer.setSize(w, h);
    renderer.setClearColor(0x000000, 0);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.0;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    if (lite) {
      renderer.shadowMap.autoUpdate = false;   // drawn on the first frame, then kept
      renderer.shadowMap.needsUpdate = true;
    }
    this.renderer = renderer;

    this.labelsEl = document.createElement('div');
    this.labelsEl.className = 'scene-labels';
    container.append(renderer.domElement, this.labelsEl);

    this.labelRenderer = new CSS2DRenderer({ element: this.labelsEl });
    this.labelRenderer.setSize(w, h);

    const scene = this.scene;
    const pmrem = new THREE.PMREMGenerator(renderer);
    scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    pmrem.dispose();

    /* ---------------------------------------------------------------- build */
    // The plinth, every prop, the group's figures, the crowd and the photo markers: sceneKit.ts.
    // Its own kit, so every mount builds the same scene (marker phases included) and dispose() can free it all.
    this.kit = createSceneKit();
    this.built = this.kit.buildScene(layout);
    scene.add(this.built.group);

    /* --------------------------------------------------------------- lights */
    // Fixed indoor light: a soft key light from high up in front of the stage, a hemisphere fill,
    // the room environment for reflections, and a gentle warm spot on the stage.
    const R = Math.max(...layout.plinth.size) / 2 + 1;   // radius of the model, for shadows and camera
    const late = !INDOOR && !!opts.lateDay;
    // late day: the player's golden-hour colours (player/engine/lights.ts: sun #ffa860-ish, sky fill #ffe0c4)
    const hemi = INDOOR ? new THREE.HemisphereLight(0xffffff, 0x8a8a8a, 0.8)
      : late ? new THREE.HemisphereLight(0xffe0c4, 0x9a7f66, 0.8) : new THREE.HemisphereLight(0xdfeeff, 0x9a8f78, 0.9);
    scene.add(hemi);

    const key = new THREE.DirectionalLight(INDOOR ? 0xfff6ea : late ? 0xffb874 : 0xfff0dc, INDOOR ? 2.6 : late ? 2.7 : 2.9);
    // late day: the sun low in the west, so shadows run long across the plinth
    if (late) key.position.set(-17, 14, 7);
    else key.position.set(INDOOR ? -9 : -14, 22, INDOOR ? 15 : 10);
    key.target.position.set(0, 0, 0);
    key.castShadow = true;
    key.shadow.mapSize.set(2048, 2048);
    Object.assign(key.shadow.camera, { left: -R - 2, right: R + 2, top: R + 2, bottom: -R - 2, near: 5, far: 80 });
    key.shadow.camera.updateProjectionMatrix();
    key.shadow.bias = -0.0004;
    key.shadow.normalBias = 0.022;
    key.shadow.radius = 3;
    scene.add(key, key.target);
    this.hemi = hemi;
    this.key = key;
    this.lite = lite;
    if (!INDOOR && lite) this.addNightLights(layout);

    /* --------------------------------------------------------------- camera */
    const aspect = w / h;
    const camera = new THREE.PerspectiveCamera(fovFor(aspect), aspect, 0.1, 200);
    this.camera = camera;
    const target = new THREE.Vector3(0, 0.4, 0);
    {
      // ambient and the preview dioramas (pan): a step further back, so the whole plinth stays in a tall panel while it turns
      const dist = fitDistance(aspect, camera.fov, R) * (this.ambient || opts.pan ? 1.15 : 1);
      const polar = 0.92, az = -0.38;   // ~37 deg elevation, from behind the audience, a little to the left
      camera.position.set(
        target.x + dist * Math.sin(polar) * Math.sin(az),
        target.y + dist * Math.cos(polar),
        target.z + dist * Math.sin(polar) * Math.cos(az));
      camera.lookAt(target);
    }

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.target.copy(target);
    controls.enableDamping = true;
    controls.dampingFactor = 0.06;
    controls.enablePan = !!opts.pan && !this.ambient;
    controls.screenSpacePanning = true;
    this.panLimit = R * 0.75;
    controls.rotateSpeed = 0.7;
    controls.minDistance = 7;
    controls.maxDistance = 80;
    controls.minPolarAngle = 0.2;
    controls.maxPolarAngle = 1.3;
    controls.autoRotateSpeed = 0.55;   // ~110 s per full orbit
    controls.update();
    // wheel and trackpad zoom of our own (three/wheelZoom.ts: OrbitControls' was far too slow on a trackpad)
    if (!this.ambient) this.removeWheelZoom = attachWheelZoom(controls, camera, renderer.domElement);
    if (this.ambient) {
      // auto-rotate still runs in update(); only the pointer and wheel handling is off, and touches scroll the page
      controls.enabled = false;
      renderer.domElement.style.touchAction = 'auto';
      renderer.domElement.style.pointerEvents = 'none';
    }
    this.controls = controls;

    /* ---------------------------------------------------- auto-orbit logic */
    this.orbitOn = !this.reducedMotion;
    controls.autoRotate = this.orbitOn;
    controls.addEventListener('start', this.onControlsStart);
    controls.addEventListener('end', this.onControlsEnd);
    this.reduceMQ.addEventListener('change', this.onMotionPref);

    /* ------------------------------------------------------- palette, size */
    this.kit.setPaletteMode(opts.palette ?? 'natural');
    this.resizeObserver = new ResizeObserver(() => this.onResize());
    this.resizeObserver.observe(container);

    /* ----------------------------------------------------------------- loop */
    // only while it can be seen: the tab is visible and the container is on screen
    document.addEventListener('visibilitychange', this.updateRunning);
    this.intersection = new IntersectionObserver((entries) => {
      this.inView = entries.some((e) => e.isIntersecting);
      this.updateRunning();
    });
    this.intersection.observe(container);
    this.updateRunning();
  }

  /** Auto-orbit on or off (the page's orbit button). */
  get autoOrbit(): boolean {
    return this.orbitOn;
  }

  setAutoOrbit(on: boolean): void {
    this.orbitOn = on;
    clearTimeout(this.idleTimer);
    this.controls.autoRotate = on;
    this.onOrbitChange?.(on);
  }

  /** The time of day on an outdoor place, in minutes (the Build screen's preview runs from morning to dusk with the
   *  build's progress). The sun's path, colour and strength follow the player's (player/util.ts sunAt,
   *  engine/lights.ts applyLight), scaled to this view's lights. Indoor places ignore it. */
  setTimeOfDay(minutes: number): void {
    if (this.indoor || this.disposed) return;
    const s = dayLight(minutes);   // sunAt, with the night running on until dawn (three/timeOfDay.ts)
    const az = lerp(-0.9, 0.9, s.p) * Math.PI * 0.75;   // east (morning) to west (evening)
    const elev = Math.max(0.12, s.elev);
    // by night the key light becomes a cool moon, high up from the south-west
    const pos = new THREE.Vector3(Math.sin(az) * 22, elev * 22 + 3, Math.cos(az) * 12 + 6).lerp(new THREE.Vector3(-8, 20, 10), s.after);
    this.key.position.copy(pos);
    const warm = 1 - Math.min(1, s.elev * 1.6);
    this.key.color.set(0xfff0dc).lerp(new THREE.Color(0xffa860), warm).lerp(new THREE.Color(0x9fb6e0), s.after);
    this.key.intensity = lerp(1.7, 2.9, Math.min(1, s.elev * 1.5)) * (1 - s.after * 0.65);
    this.hemi.color.set(0xdfeeff).lerp(new THREE.Color(0xffe0c4), warm * 0.7).lerp(new THREE.Color(0x8fa6d6), s.after);
    this.hemi.intensity = lerp(0.75, 0.9, Math.min(1, s.elev * 1.4)) * (1 - s.after * 0.35);
    // the night's lights come on from dusk: point lights, and the embers and bulbs glow brighter
    const on = Math.min(1, s.after * 1.4);
    for (const n of this.nightLights) n.light.intensity = n.max * on;
    for (const g of this.glowMats) g.mat.emissiveIntensity = lerp(g.day, g.night, on);
    // lite keeps the shadows between frames: the light moved, so redraw them with the next frame (every time, so the
    // shadows move as smoothly as the light; a threshold here made them jump)
    if (this.lite) this.renderer.shadowMap.needsUpdate = true;
  }

  /** A few cheap point lights (no shadows), off until dusk: a warm glow over the grill or fire, one under each lamp
   *  and a soft one over the group. At most four. Plus the kit's ember and bulb materials, to glow brighter. */
  private addNightLights(layout: SceneLayout): void {
    const add = (color: number, max: number, dist: number, x: number, y: number, z: number) => {
      if (this.nightLights.length >= 4) return;
      const light = new THREE.PointLight(color, 0, dist, 2);
      light.position.set(x, y, z);
      this.scene.add(light);
      this.nightLights.push({ light, max });
    };
    for (const p of layout.props) {
      const at = (p as { at?: [number, number] }).at;
      if (!at) continue;
      if (['kettleGrill', 'firePit'].includes(p.type)) add(0xff7a3c, 9, 5, at[0], 1.1, at[1]);
      else if (p.type === 'streetLamp') add(0xffc8a0, 14, 7, at[0], 3.3, at[1]);
      else if (p.type === 'stringLights') add(0xffc8a0, 8, 5, at[0], 2.1, at[1]);
    }
    const people = (layout.people ?? []).map((p) => (p as { at?: [number, number] }).at).filter((a): a is [number, number] => !!a);
    if (people.length) {
      const x = people.reduce((n, a) => n + a[0], 0) / people.length, z = people.reduce((n, a) => n + a[1], 0) / people.length;
      add(0xffb48a, 6, 6, x, 1.8, z);
    }
    for (const [mat, night] of [[this.kit.MAT.ember, 2.4], [this.kit.MAT.bulb, 2.2]] as const) {
      const m = mat as THREE.MeshStandardMaterial;
      if (m?.isMeshStandardMaterial) this.glowMats.push({ mat: m, day: m.emissiveIntensity, night });
    }
  }

  /** 'natural' or 'clay', for this view's scene. */
  setPaletteMode(mode: PaletteMode): void {
    this.kit.setPaletteMode(mode);
  }

  /** Stops the loop and frees the renderer, the scene's geometries, materials and textures, and the DOM it added. */
  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.renderer.setAnimationLoop(null);
    this.removeWheelZoom?.();
    document.removeEventListener('visibilitychange', this.updateRunning);
    this.intersection.disconnect();
    clearTimeout(this.idleTimer);
    this.resizeObserver.disconnect();
    this.reduceMQ.removeEventListener('change', this.onMotionPref);
    this.controls.removeEventListener('start', this.onControlsStart);
    this.controls.removeEventListener('end', this.onControlsEnd);
    this.controls.dispose();

    const geometries = new Set<THREE.BufferGeometry>();
    const materials = new Set<THREE.Material>();
    this.scene.traverse((o) => {
      const m = o as THREE.Mesh;
      if (m.isMesh) {
        geometries.add(m.geometry);
        for (const mt of Array.isArray(m.material) ? m.material : [m.material]) materials.add(mt);
        if ((m as THREE.InstancedMesh).isInstancedMesh) (m as THREE.InstancedMesh).dispose();
      }
    });
    // the kit's materials, also those no mesh of this scene uses
    for (const mt of Object.values(this.kit.MAT)) materials.add(mt);
    for (const g of geometries) g.dispose();
    for (const mt of materials) {
      const rec = mt as unknown as Record<string, unknown>;
      for (const k of TEXTURE_KEYS) {
        const tex = rec[k];
        if (tex instanceof THREE.Texture) tex.dispose();
      }
      mt.dispose();
    }
    this.scene.environment?.dispose();
    this.scene.clear();

    this.renderer.dispose();
    this.renderer.forceContextLoss();
    this.renderer.domElement.remove();
    this.labelsEl.remove();
  }

  /* ------------------------------------------------------------- internal */
  private size() {
    return { w: Math.max(1, this.container.clientWidth), h: Math.max(1, this.container.clientHeight) };
  }

  private updateRunning = () => {
    const run = !this.disposed && !document.hidden && this.inView;
    if (run === this.running) return;
    this.running = run;
    if (run) this.clock.getDelta();   // don't count the paused time as one long step
    this.renderer.setAnimationLoop(run ? this.frame : null);
  };

  private onControlsStart = () => {
    clearTimeout(this.idleTimer);
    this.controls.autoRotate = false;
  };

  private onControlsEnd = () => {
    clearTimeout(this.idleTimer);
    if (this.orbitOn) this.idleTimer = window.setTimeout(() => { if (this.orbitOn) this.controls.autoRotate = true; }, 4000);
  };

  private onMotionPref = (e: MediaQueryListEvent) => {
    this.reducedMotion = e.matches;
    if (this.reducedMotion) this.setAutoOrbit(false);
  };

  private onResize() {
    if (this.disposed) return;
    const { w, h } = this.size();
    const aspect = w / h;
    this.camera.aspect = aspect;
    this.camera.fov = fovFor(aspect);
    this.camera.updateProjectionMatrix();
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, this.maxPixelRatio));
    this.renderer.setSize(w, h);
    this.labelRenderer.setSize(w, h);
    if (!this.running) this.draw();   // paused off screen: still show the new size when it comes back
  }

  private frame = (time: number) => {
    if (this.ambient) {
      if (time - this.lastFrame < AMBIENT_FRAME_MS - 2) return;   // 30 fps is plenty for a slow turn
      this.lastFrame = time;
    }
    this.draw();
  };

  private draw() {
    const { camera, built, reducedMotion } = this;
    const dt = Math.min(this.clock.getDelta(), 0.1);
    if (!reducedMotion) this.t += dt;
    for (const mk of built.markers) {
      mk.f.position.y = mk.h + (reducedMotion ? 0 : Math.sin(this.t * 0.9 + mk.phase) * 0.035);
      mk.f.rotation.y = Math.atan2(camera.position.x - mk.f.position.x, camera.position.z - mk.f.position.z) + mk.yawOffset;
    }
    this.controls.update(dt);
    // panned too far: pull target and camera back together, so the plinth never leaves the view
    const tg = this.controls.target;
    const off = Math.hypot(tg.x, tg.z);
    if (off > this.panLimit || tg.y < 0 || tg.y > 3) {
      const k = off > this.panLimit ? this.panLimit / off : 1;
      this.panOffset.set(tg.x * k - tg.x, THREE.MathUtils.clamp(tg.y, 0, 3) - tg.y, tg.z * k - tg.z);
      tg.add(this.panOffset);
      camera.position.add(this.panOffset);
    }
    this.renderer.render(this.scene, camera);
    this.labelRenderer.render(this.scene, camera);
  }
}

/* ------------------------------------------------------------ camera fit */
const fovFor = (a: number) => (a < 0.8 ? 44 : a < 1.2 ? 38 : 32);

function fitDistance(a: number, fov: number, R: number) {
  const t = Math.tan(THREE.MathUtils.degToRad(fov / 2));
  const k = R / 8.2;   // tuned for a 15 m plinth
  const rV = 7.0 * k / t;
  const rH = (a < 1 ? 8.6 : 13.8) * k / (t * a);
  return THREE.MathUtils.clamp(Math.max(rV, rH), 10, 70);
}
