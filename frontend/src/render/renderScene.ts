// Headless screenshots of one place for the visual review (backend/services/review.py, render.py): the app's own
// scene kit and the lights of SceneView (outdoor or indoor, no late day), without controls, tags or photo poles.
// Built on its own (npm run build:render -> dist-render/render.html); render.py opens that page in headless
// Chromium and calls window.renderScene(layout). Also works on the dev server: /render.html.
//
// Views (fixed, so the same layout always gives the same pictures):
// - top: straight down, north up, a 1 m grid with metre numbers on the edges, every prop's id and the group's names;
// - four diagonal views from 35 degrees up: from the south-west, south-east, north-east and north-west.
import * as THREE from 'three';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { createSceneKit, type SceneLayout, type Venue } from '../three/sceneKit.ts';

export interface RenderOptions {
  width?: number;
  height?: number;
  /** JPEG quality, 0-1 */
  quality?: number;
  /** multisampling (costly in software WebGL); only the page's first render sets it */
  antialias?: boolean;
  /** shadow map size in pixels */
  shadowSize?: number;
}

export interface RenderedView {
  name: string;
  label: string;
  /** data:image/jpeg;base64,... */
  image: string;
}

const ORBITS: [string, string, number][] = [
  ['sw', 'from the south-west', -45], ['se', 'from the south-east', 45],
  ['ne', 'from the north-east', 135], ['nw', 'from the north-west', -135],
];
const BACKGROUND = 0xf1ede6;

export function renderScene(layout: SceneLayout, opts: RenderOptions = {}): RenderedView[] {
  const w = opts.width ?? 1024, h = opts.height ?? 768, q = opts.quality ?? 0.85;
  const venue: Venue = layout.venue && typeof layout.venue === 'object' ? layout.venue : { kind: String(layout.venue || 'venue'), indoor: true, ground: 'floor' };
  const indoor = venue.indoor !== false;

  const renderer = sharedRenderer(opts.antialias ?? true);
  renderer.setSize(w, h);

  const scene = new THREE.Scene();
  scene.environment = environment!;

  const kit = createSceneKit();
  const built = kit.buildScene(layout, { markers: false, tag: false });
  scene.add(built.group);
  kit.setPaletteMode('natural');

  // SceneView's light (not the late day)
  const R = Math.max(...layout.plinth.size) / 2 + 1;
  scene.add(indoor ? new THREE.HemisphereLight(0xffffff, 0x8a8a8a, 0.8) : new THREE.HemisphereLight(0xdfeeff, 0x9a8f78, 0.9));
  const key = new THREE.DirectionalLight(indoor ? 0xfff6ea : 0xfff0dc, indoor ? 2.6 : 2.9);
  key.position.set(indoor ? -9 : -14, 22, indoor ? 15 : 10);
  key.castShadow = true;
  key.shadow.mapSize.set(opts.shadowSize ?? 2048, opts.shadowSize ?? 2048);
  Object.assign(key.shadow.camera, { left: -R - 2, right: R + 2, top: R + 2, bottom: -R - 2, near: 5, far: 80 });
  key.shadow.camera.updateProjectionMatrix();
  key.shadow.bias = -0.0004;
  key.shadow.normalBias = 0.022;
  scene.add(key, key.target);

  const out: RenderedView[] = [];
  const [W, D] = layout.plinth.size;

  // top view: orthographic, north up (camera up = -z), east to the right
  {
    const pad = 1.4, aspect = w / h;
    let hw = W / 2 + pad, hd = D / 2 + pad;
    if (hw / hd < aspect) hw = hd * aspect; else hd = hw / aspect;
    const cam = new THREE.OrthographicCamera(-hw, hw, hd, -hd, 0.1, 100);
    cam.up.set(0, 0, -1);
    cam.position.set(0, 40, 0);
    cam.lookAt(0, 0, 0);
    const grid = new THREE.GridHelper(Math.ceil(Math.max(W, D) / 2) * 2 + 2, Math.ceil(Math.max(W, D) / 2) * 2 + 2, 0x6b6b6b, 0x9a9a9a);
    (grid.material as THREE.Material).transparent = true;
    (grid.material as THREE.Material).opacity = 0.45;
    (grid.material as THREE.Material).depthWrite = false;
    grid.position.y = 0.03;
    scene.add(grid);
    renderer.render(scene, cam);
    scene.remove(grid);
    out.push({ name: 'top', label: 'from above, north up, 1 m grid', image: overlay(renderer.domElement, cam, layout, w, h, q) });
  }

  // diagonal views
  const fov = 32;
  const dist = (R / Math.sin(THREE.MathUtils.degToRad(fov / 2))) * Math.max(1, h / w * 1.25);
  for (const [name, label, az] of ORBITS) {
    const cam = new THREE.PerspectiveCamera(fov, w / h, 0.1, 200);
    const el = THREE.MathUtils.degToRad(35), a = THREE.MathUtils.degToRad(az);
    cam.position.set(dist * Math.cos(el) * Math.sin(a), 0.4 + dist * Math.sin(el), dist * Math.cos(el) * Math.cos(a));
    cam.lookAt(0, 0.4, 0);
    renderer.render(scene, cam);
    out.push({ name, label, image: renderer.domElement.toDataURL('image/jpeg', q) });
  }

  // free this scene's geometry, materials and textures; the renderer and its compiled shaders stay for the next one
  scene.traverse((o) => {
    const m = o as THREE.Mesh;
    if (!m.isMesh) return;
    m.geometry?.dispose();
    for (const mat of (Array.isArray(m.material) ? m.material : [m.material]) as THREE.MeshStandardMaterial[]) {
      mat.map?.dispose();
      mat.alphaMap?.dispose();
      mat.dispose();
    }
  });
  renderer.renderLists.dispose();
  return out;
}

// One renderer for every render of the page: in software WebGL compiling the shaders takes most of a render (about
// 8 of 20 s on one CPU), and three.js keeps the compiled programs on the renderer, so later places are faster.
let shared: THREE.WebGLRenderer | null = null;
let environment: THREE.Texture | null = null;
function sharedRenderer(antialias: boolean) {
  if (shared) return shared;
  const renderer = new THREE.WebGLRenderer({ antialias, preserveDrawingBuffer: true });
  renderer.setPixelRatio(1);
  renderer.setClearColor(BACKGROUND, 1);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  const pmrem = new THREE.PMREMGenerator(renderer);
  environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
  pmrem.dispose();
  shared = renderer;
  return renderer;
}

// The top view with the metre numbers, the compass letters, each prop's id and each person's name drawn on it.
function overlay(src: HTMLCanvasElement, cam: THREE.OrthographicCamera, layout: SceneLayout, w: number, h: number, q: number) {
  const c = document.createElement('canvas');
  c.width = w; c.height = h;
  const g = c.getContext('2d')!;
  g.drawImage(src, 0, 0);
  const px = (x: number, z: number) => {
    const v = new THREE.Vector3(x, 0, z).project(cam);
    return [(v.x + 1) / 2 * w, (1 - v.y) / 2 * h];
  };
  const [W, D] = layout.plinth.size;
  g.font = '13px sans-serif';
  g.fillStyle = '#555';
  g.textAlign = 'center';
  g.textBaseline = 'middle';
  for (let x = Math.ceil(-W / 2); x <= W / 2; x += 2) { const [sx, sy] = px(x, -D / 2 - 0.7); g.fillText(`x ${x}`, sx, sy); }
  for (let z = Math.ceil(-D / 2); z <= D / 2; z += 2) { const [sx, sy] = px(-W / 2 - 0.8, z); g.fillText(`z ${z}`, sx, sy); }
  g.font = 'bold 16px sans-serif';
  g.fillStyle = '#333';
  for (const [t, x, z] of [['N', 0, -D / 2 - 1.15], ['S', 0, D / 2 + 1.0], ['W', -W / 2 - 1.15, 0.9], ['E', W / 2 + 0.9, 0]] as [string, number, number][]) {
    const [sx, sy] = px(x, z); g.fillText(t, sx, sy);
  }
  const label = (text: string, x: number, z: number, bg: string, fg: string) => {
    const [sx, sy] = px(x, z);
    g.font = '12px sans-serif';
    const tw = g.measureText(text).width + 8;
    g.fillStyle = bg;
    g.beginPath(); g.roundRect(sx - tw / 2, sy - 9, tw, 18, 4); g.fill();
    g.fillStyle = fg;
    g.fillText(text, sx, sy);
  };
  for (const p of layout.props) if (p.id) label(p.id, p.at[0], p.at[1], 'rgba(255,255,255,0.82)', '#222');
  for (const f of layout.people || []) label(f.name, f.at[0], f.at[1] - 0.45, 'rgba(40,40,40,0.82)', '#fff');
  return c.toDataURL('image/jpeg', q);
}

declare global {
  interface Window {
    renderScene: typeof renderScene;
    renderReady: boolean;
  }
}
