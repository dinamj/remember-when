// Covers for the "Your days" cards: a still of a place's diorama, drawn once into an image.
//
// One shared WebGL renderer for every cover, never one per card: browsers cap the live WebGL contexts (about 16),
// and the preview diorama on the page already holds one. The covers are drawn one after another (a queue), each
// scene is built, drawn, read back into a JPEG data URL on a 2D canvas (with a soft sky behind the plinth) and freed.
// The light is a fixed warm afternoon, like the preview dioramas' late day; the camera a fixed three-quarter view,
// a little closer than the turntable's, so the plinth fills the card.
//
// The covers are kept in memory and in localStorage (key: day id and build time; see DayCovers in screens/Days.tsx),
// so a day is drawn once per build and browser. Storage that is full or blocked only costs a redraw.
import * as THREE from 'three';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { createSceneKit, type SceneLayout, type Venue } from './sceneKit.ts';

/** Cover size in pixels (4:3); the cards show it with object-fit: cover. */
const W = 640, H = 480;

let renderer: THREE.WebGLRenderer | null = null;
let queue: Promise<unknown> = Promise.resolve();

function sharedRenderer(): THREE.WebGLRenderer {
  if (renderer) return renderer;
  const r = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
  r.setPixelRatio(1);
  r.setSize(W, H, false);
  r.setClearColor(0x000000, 0);
  r.outputColorSpace = THREE.SRGBColorSpace;
  r.toneMapping = THREE.ACESFilmicToneMapping;
  r.toneMappingExposure = 1.0;
  r.shadowMap.enabled = true;
  r.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer = r;
  return r;
}

/** Frees the shared renderer (the Days page calls it on leaving); the next cover makes a new one. */
export function releaseCoverRenderer(): void {
  if (!renderer) return;
  const r = renderer;
  renderer = null;
  // after the covers still in the queue
  queue = queue.then(() => { r.dispose(); r.forceContextLoss(); }, () => { r.dispose(); r.forceContextLoss(); });
}

/** A JPEG data URL of the layout's diorama. Queued: one cover is drawn at a time. */
export function renderCover(layout: SceneLayout): Promise<string> {
  const job = queue.then(() => draw(layout));
  queue = job.catch(() => undefined);
  return job;
}

function draw(layout: SceneLayout): string {
  const r = sharedRenderer();
  const venue: Venue = layout.venue && typeof layout.venue === 'object' ? layout.venue : { kind: layout.venue || 'venue', indoor: true, ground: 'floor' };
  const indoor = venue.indoor !== false;
  const scene = new THREE.Scene();
  const pmrem = new THREE.PMREMGenerator(r);
  scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
  pmrem.dispose();

  // without photo markers and name tags: a picture of the place, not of the player's controls
  const kit = createSceneKit();
  const built = kit.buildScene({ ...layout, photos: [] }, { markers: false, tag: false });
  kit.setPaletteMode('natural');
  scene.add(built.group);

  // a warm afternoon (outdoors: the preview's late-day colours, the sun a little higher); indoors the stage light
  const R = Math.max(...layout.plinth.size) / 2 + 1;
  const hemi = indoor ? new THREE.HemisphereLight(0xffffff, 0x8a8a8a, 0.8) : new THREE.HemisphereLight(0xffe6cc, 0x9a8670, 0.85);
  const key = new THREE.DirectionalLight(indoor ? 0xfff6ea : 0xffc488, indoor ? 2.6 : 2.8);
  if (indoor) key.position.set(-9, 22, 15);
  else key.position.set(-16, 17, 9);
  key.castShadow = true;
  key.shadow.mapSize.set(2048, 2048);
  Object.assign(key.shadow.camera, { left: -R - 2, right: R + 2, top: R + 2, bottom: -R - 2, near: 5, far: 80 });
  key.shadow.camera.updateProjectionMatrix();
  key.shadow.bias = -0.0004;
  key.shadow.normalBias = 0.022;
  key.shadow.radius = 3;
  scene.add(hemi, key, key.target);

  // the turntable's start view (about 37 degrees down, a little from the left), closer: a crop of the plinth
  const camera = new THREE.PerspectiveCamera(34, W / H, 0.1, 200);
  const target = new THREE.Vector3(0, -0.3, 0);
  const dist = (R * 0.8) / Math.tan(THREE.MathUtils.degToRad(34 / 2));
  const polar = 0.9, az = -0.38;
  camera.position.set(dist * Math.sin(polar) * Math.sin(az), target.y + dist * Math.cos(polar), dist * Math.sin(polar) * Math.cos(az));
  camera.lookAt(target);

  r.shadowMap.needsUpdate = true;
  r.render(scene, camera);

  // onto a soft sky (outdoors) or a quiet room tone (indoors), as a JPEG
  const c = document.createElement('canvas');
  c.width = W;
  c.height = H;
  const g = c.getContext('2d')!;
  const sky = g.createLinearGradient(0, 0, 0, H);
  if (indoor) {
    sky.addColorStop(0, '#d3dce4');
    sky.addColorStop(1, '#eef1f3');
  } else {
    sky.addColorStop(0, '#c6dcee');
    sky.addColorStop(0.55, '#dbe8f2');
    sky.addColorStop(1, '#f1dfd1');
  }
  g.fillStyle = sky;
  g.fillRect(0, 0, W, H);
  g.drawImage(r.domElement, 0, 0, W, H);
  const url = c.toDataURL('image/jpeg', 0.84);

  free(scene, kit.MAT);
  r.renderLists.dispose();
  return url;
}

const TEXTURE_KEYS = ['map', 'alphaMap', 'emissiveMap', 'normalMap', 'roughnessMap', 'metalnessMap', 'aoMap'] as const;

/** The scene's geometries, materials and textures (as SceneView.dispose does). */
function free(scene: THREE.Scene, kitMaterials: Record<string, THREE.Material>): void {
  const geometries = new Set<THREE.BufferGeometry>();
  const materials = new Set<THREE.Material>(Object.values(kitMaterials));
  scene.traverse((o) => {
    const m = o as THREE.Mesh;
    if (m.isMesh) {
      geometries.add(m.geometry);
      for (const mt of Array.isArray(m.material) ? m.material : [m.material]) materials.add(mt);
      if ((m as THREE.InstancedMesh).isInstancedMesh) (m as THREE.InstancedMesh).dispose();
    }
    const l = o as THREE.DirectionalLight;
    if (l.isDirectionalLight) l.shadow.dispose();
  });
  for (const g of geometries) g.dispose();
  for (const mt of materials) {
    const rec = mt as unknown as Record<string, unknown>;
    for (const k of TEXTURE_KEYS) {
      const tex = rec[k];
      if (tex instanceof THREE.Texture) tex.dispose();
    }
    mt.dispose();
  }
  scene.environment?.dispose();
  scene.clear();
}
