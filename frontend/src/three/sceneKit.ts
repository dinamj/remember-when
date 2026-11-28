// The scene kit: builds one place of a day as a clay diorama from a layout (layout-<place>.json from
// pipeline/run_day.py): the plinth with its edges, every prop in the catalog, the group's figures and the crowd.
//
//   import { createSceneKit } from './sceneKit.ts';
//   const kit = createSceneKit();
//   const s = kit.buildScene(layout, { markers: true, tag: null, table: true });
//   scene.add(s.group); kit.setPaletteMode('natural');
//
// Why a factory: the JS kit is a factory too (window.createSceneKit), and its state is per kit: the materials (MAT,
// recoloured in place by setPaletteMode), the marker phase randomness, every batch and slide built so far (for
// recolouring). One kit per view keeps a page that builds a scene the same on every mount (React StrictMode mounts
// twice, the dev page switches places without a reload) and lets the view dispose everything it built.
// The module also exports a default kit (buildScene, makeFigure, setPaletteMode, PROPS, MAT) for code that wants
// one shared kit per page.
//
// World: metres, x = east, z = south, rot in degrees, counter-clockwise seen from above (0 = front faces +z / south,
// 90 = east). Builds are synchronous and use the kit's state, reset per build, so build one scene at a time.
import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js';
import { CSS2DObject } from 'three/examples/jsm/renderers/CSS2DRenderer.js';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import { PALETTES as BASE_PALETTES, paletteHex, type Palette, type PaletteMode } from './scenePalettes.ts';

/* ================================================================== types */
// The layout spec, as written by pipeline/run_day.py (to_layout) and read by buildScene. Colour fields are
// master-palette names (see palette.ts); they stay plain strings because the model writes them, and an unknown
// name throws when it is painted (the prop or figure is then skipped with a warning).

/** [x, z] in metres. */
export type Vec2 = [number, number];
export type Side = 'north' | 'south' | 'east' | 'west';

export interface Venue {
  kind: string;
  indoor?: boolean;
  /** floor, carpet, grass, sand, pavement, gravel, forest floor */
  ground?: string;
  /** palette name; overrides the colour that `ground` implies */
  ground_color?: string;
}

/** A plinth edge: water (cuts a pond band), street, building front, tree line, fence or hedge, open. */
export interface Edge {
  side: Side;
  kind: string;
  depth_m?: number;
}

export interface Zone {
  id: string;
  label: string;
  at: Vec2;
}

/**
 * Everything a prop builder reads. Which fields matter depends on the type (see the comment on each builder in
 * PROPS). size is a number for some types (plant: scale; table with shape 'round': radius) and an array for the rest.
 */
export interface PropParams {
  id?: string;
  at: Vec2;
  /** degrees, counter-clockwise seen from above; 0 = front faces +z */
  rot?: number;
  /** id of a block, deck, table, blanket or jetty this stands on */
  on?: string;
  /** base height when not `on` anything */
  y?: number;
  size?: number | number[];
  color?: string;
  seed?: number;
  // seatBlock
  cols?: number;
  rows?: number;
  pitch?: Vec2;
  /** 'all' fills every seat not taken by a named person */
  seated?: string;
  // bistroTable
  chairs?: number;
  // screen
  slide?: Slide;
  // table; railing (its height)
  shape?: 'round' | 'rect';
  height?: number;
  // deck: the sides with a railing, in its own frame (front = the side `rot` faces)
  rails?: ('front' | 'back' | 'left' | 'right')[];
  // plant
  potColor?: string;
  leafColor?: string;
  // people (personSeated, personStanding)
  /** [seatBlock id, row, col] */
  seat?: [string, number, number];
  seatH?: number;
  name?: string;
  shirt?: string;
  legs?: string;
  hair?: Hair;
  pose?: string;
  holding?: string;
}

/** One entry of layout.props. */
export interface PropSpec extends PropParams {
  type: string;
}

export interface Slide {
  title?: string;
  subtitle?: string;
}

/** One entry of layout.people: a named person of the group, from the venue call. */
export interface PersonSpec {
  id: string;
  name: string;
  shirt?: string;
  legs?: string;
  at: Vec2;
  /** 'standing', 'seated' or 'on the ground' (anything but 'standing' sits) */
  pose: string;
  rot?: number;
  doing?: string;
  based_on?: string[];
  /** id of the prop they sit at, on or next to */
  prop?: string;
  /** 'snack' or 'drink' */
  holding?: string;
  /** a key of POSES */
  arms?: string;
}

/** One entry of layout.photos: a photo spot. */
export interface PhotoSpec {
  at: Vec2;
  h?: number;
  on?: string;
  y?: number;
}

export interface SceneLayout {
  name?: string;
  /** an object, or (older layouts) just the kind as a string, which means indoor with a floor */
  venue?: Venue | string;
  plinth: { size: Vec2 };
  edges?: Edge[];
  zones?: Zone[];
  props: PropSpec[];
  photos?: PhotoSpec[];
  people?: PersonSpec[];
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- debug info from the pipeline, never read here
  _meta?: Record<string, any>;
}

export interface BuildOptions {
  /** build the photo markers from layout.photos (default true; the page animates result.markers) */
  markers?: boolean;
  /**
   * false for no name tags, a function (name, person) => Object3D for the page's own, or unset / null for an HTML
   * tag (needs a CSS2DRenderer and a .tag style on the page).
   */
  tag?: false | null | ((name: string, person: PropParams) => THREE.Object3D | null | undefined);
  /** the shadow catcher and contact shadow under the model (default true) */
  table?: boolean;
}

/** Where a named figure ends up, worked out by planPeople before the props are built. */
export interface FigurePlan {
  id: string;
  name: string;
  shirt?: string;
  legs?: string;
  hair: Hair;
  holding?: string;
  pose?: string;
  at: Vec2;
  rot?: number;
  seated: boolean;
  seatH: number;
  snapped: boolean;
  doing?: string;
  seat?: [string, number, number];
  on?: string;
}

/** A photo marker; the page bobs f up and down around h and turns it to the camera. */
export interface Marker {
  f: THREE.Group;
  h: number;
  phase: number;
  yawOffset: number;
}

export interface BuiltScene {
  group: THREE.Group;
  plans: FigurePlan[];
  markers: Marker[];
  tags: THREE.Object3D[];
  W: number;
  D: number;
  big: number;
  /** the height of the walkable top at a point: the floor, or a stage block or jetty someone could stand on */
  floorAt: (x: number, z: number) => number;
  indoor: boolean;
}

export interface FigureOptions {
  shirt?: string;
  legs?: string;
  pose?: string;
}

/** A figure from makeFigure; userData.shoulderL / shoulderR turn the arms. */
export interface FigureUserData {
  shoulderL: THREE.Group;
  shoulderR: THREE.Group;
  headY: number;
}

/** A prop builder: takes one layout entry and builds it into the current scene. */
export type PropBuilder = (p: PropParams) => THREE.Object3D | void;

/** Arm pose: [shoulderPitch, spread, elbowBend]. */
export type Arm = [number, number, number];
export type Hair = 'none' | 'short' | 'long';

export type SceneKit = ReturnType<typeof createSceneKit>;

/* ============================================================ shared, pure */

// deterministic randomness so the model looks the same on every load
export function mulberry32(a: number): () => number {
  return function () {
    a |= 0; a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// Wooden-mannequin style figure (as in the barbecue scene): capsule torso, sphere head,
// two-segment arms, now with sleeves, hands and optional hair.
// Arms: [shoulderPitch, spread, elbowBend]. Negative pitch raises the arm forward.
export const POSES: Record<string, [Arm, Arm]> = {
  // seated
  lap:     [[-0.32, 0.06, 1.05], [-0.32, 0.06, 1.05]],
  chin:    [[-0.32, 0.06, 1.05], [-0.62, -0.12, 2.35]],
  folded:  [[-0.18, -0.1, 1.45], [-0.18, -0.1, 1.45]],
  eat:     [[-0.32, 0.06, 1.05], [-1.1, -0.32, 2.1]],
  // standing
  relaxed: [[0.04, 0.1, 0.15], [0.04, 0.1, 0.15]],
  present: [[-0.55, 0.06, 0.75], [-0.85, 0.5, 0.35]],
  chat:    [[0.04, 0.12, 0.25], [-0.35, 0.05, 1.25]],
};

/* ================================================================== kit */

type ClayRole = 'figure' | 'hair' | 'fabric' | 'surface';
type Part = 'shirt' | 'legs' | 'skin' | 'hair';
interface BatchItem { m: THREE.Matrix4; color?: string }
interface Batch {
  geo: THREE.BufferGeometry;
  material: THREE.Material;
  role: ClayRole | null;
  items: BatchItem[];
  mesh?: THREE.InstancedMesh;
}
interface Hand { grip: THREE.Group; up: THREE.Group; shoulder: THREE.Group }
interface FigureBuild { g: THREE.Group; hands: Record<'L' | 'R', Hand>; headY: number }
interface FigureParams { seated?: boolean; seatH?: number; pose?: string; hair?: Hair; lo?: boolean }
type SeatAt = (r: number, c: number) => { x: number; z: number; y: number; yaw: number };

export function createSceneKit() {

let root!: THREE.Group;   // the group the current build adds to
let OPTS: BuildOptions = {};
let TAGS: THREE.Object3D[] = [];

const rand = mulberry32(2211);

/* -------------------------------------------------------------- materials */
// Every material is keyed so the colour versions can recolour it in place.
// The colour passed here is the "Clay" value (neutral greys, high roughness, no textures).
const mat = (color: number, roughness = 0.92, o: THREE.MeshStandardMaterialParameters = {}) => {
  const m = new THREE.MeshStandardMaterial({ color, roughness, metalness: 0, envMapIntensity: 0.3, ...o });
  m.userData.clay = color;
  return m;
};
const WHITE = 0xf6f6f6, FABRIC = 0xdedede, FRAME = 0xbdbdbd, METAL = 0xc4c4c4, DARK = 0x9d9d9d;
const RIM = 0xfbfbfb, PLANT = 0xebebeb, FIGURE = 0xf8f8f8;
const DS = { side: THREE.DoubleSide };

// Keyed by material name; colours named in the LAYOUT get their own keys ("role.name"), added by paint().
const MAT: Record<string, THREE.MeshStandardMaterial> = {
  base:          mat(0xcdcdcd, 0.95),
  floor:         mat(0xebebeb, 1.0),
  floorSide:     mat(0xdddddd, 0.95),
  floorSideOutdoor: mat(0xdddddd, 0.95),   // natural: wood
  block:         mat(0xe2e2e2, 1.0),
  lectern:       mat(WHITE, 0.7),
  screenFrame:   mat(DARK, 0.5),
  screenStand:   mat(FRAME, 0.6),
  slideBg:       mat(0xc9c9c9),       // colour only: read by drawSlide()
  slideAccent:   mat(0xe4e4e4),       // colour only
  slideInk:      mat(0xfafafa),       // colour only
  speaker:       mat(DARK, 0.75),
  speakerGrille: mat(FRAME, 0.9),
  sofa:          mat(0xd2d2d2, 1.0),
  sofaLegs:      mat(FRAME, 0.6),
  loungeSeat:    mat(FABRIC, 1.0, DS),
  chrome:        mat(METAL, 0.4),
  chairShell:    mat(RIM, 0.6),
  chairLegs:     mat(METAL, 0.45),
  tableTop:      mat(RIM, 0.6),
  tableLegs:     mat(METAL, 0.45),
  laptop:        mat(METAL, 0.5),
  laptopScreen:  mat(DARK, 0.4),
  pot:           mat(DARK, 0.8),
  plantLeaf:     mat(PLANT, 0.9, { side: THREE.DoubleSide, flatShading: true }),
  plantStem:     mat(0xd6d6d6, 0.9),
  signPole:      mat(METAL, 0.45),
  signPanel:     mat(RIM, 0.6),
  snack:         mat(0xe9e9e9, 0.85),
  drink:         mat(FRAME, 0.6),
  // generic scene: ground, edges and the outdoor / shop props
  water:         mat(0xd6d6d6, 0.35),
  street:        mat(0xbdbdbd, 1.0),
  pavement:      mat(0xe4e4e4, 1.0),
  curb:          mat(0xd2d2d2, 1.0),
  wood:          mat(0xdedede, 0.9),
  woodDark:      mat(0xcfcfcf, 0.9),
  metalDark:     mat(DARK, 0.5),
  bistro:        mat(0xd9d9d9, 0.6),
  glass:         mat(0xffffff, 0.1, { transparent: true, opacity: 0.28, depthWrite: false }),
  counter:       mat(0xe6e6e6, 0.9),
  bread:         mat(0xd4d4d4, 0.9),
  pastry:        mat(0xe0e0e0, 0.85),
  grillMetal:    mat(0xd0d0d0, 0.5),
  grillDark:     mat(DARK, 0.6),
  fabric:        mat(FABRIC, 1.0, DS),
  cooler:        mat(0xe8e8e8, 0.6),
  blanket:       mat(0xe2e2e2, 1.0),
  parasol:       mat(0xeaeaea, 0.9, DS),
  bikeFrame:     mat(0xd5d5d5, 0.5),
  tire:          mat(DARK, 0.8),
  trunk:         mat(0xcfcfcf, 0.95),
  treeRound:     mat(PLANT, 0.95, { flatShading: true }),
  treeConifer:   mat(0xe2e2e2, 0.95, { flatShading: true }),
  bush:          mat(PLANT, 0.95, { flatShading: true }),
  rock:          mat(0xd8d8d8, 0.95, { flatShading: true }),
  reeds:         mat(0xe4e4e4, 0.95),
  boatHull:      mat(WHITE, 0.6),
  tent:          mat(0xe0e0e0, 0.95, DS),
  net:           mat(0xffffff, 0.9, { transparent: true, opacity: 0.45, side: THREE.DoubleSide, depthWrite: false }),
  ball:          mat(0xeeeeee, 0.6),
  board:         mat(DARK, 0.8),
  bin:           mat(0xd6d6d6, 0.7),
  bulb:          mat(0xffffff, 0.4, { emissive: 0xfff1c9, emissiveIntensity: 0.6 }),
  ember:         mat(0xd0d0d0, 0.6, { emissive: 0xff5a1e, emissiveIntensity: 0.5 }),
  // photo markers
  ring:          mat(0xb9b9b9, 1.0, { polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 }),
  stem:          mat(0xc2c2c2, 1.0),
  markerRim:     mat(RIM, 0.6),
  photo:         mat(0xdedede, 0.8),
  // colours named in the LAYOUT get their own keys, added by paint()
};

/* ------------------------------------------------------- colour versions */
// Palettes live in scenePalettes.ts. Each kit copies them, because paint() adds the layout's colours to its
// natural palette (the JS kit adds them to the shared window.PALETTES; the values are the same either way).
const PALETTES: Record<PaletteMode, Palette> = { clay: { ...BASE_PALETTES.clay }, natural: { ...BASE_PALETTES.natural } };
let currentMode: PaletteMode = 'clay';

// A colour named in the LAYOUT (e.g. a shirt or the carpet). role sets the Clay look:
// in Clay every figure is white and every fabric light grey, whatever the colour name.
const CLAY_ROLE: Record<ClayRole, { hex: number; rough: number; o?: THREE.MeshStandardMaterialParameters }> = {
  figure:  { hex: FIGURE,   rough: 0.55 },
  hair:    { hex: 0xe3e3e3, rough: 0.7 },
  fabric:  { hex: FABRIC,   rough: 1.0, o: DS },
  surface: { hex: 0xe2e2e2, rough: 1.0 },
};
function paint(role: ClayRole, name: string): THREE.MeshStandardMaterial {
  const key = role + '.' + name;
  if (!MAT[key]) {
    const r = CLAY_ROLE[role];
    MAT[key] = mat(r.hex, r.rough, r.o || {});
    PALETTES.natural[key] = paletteHex(name);   // throws on unknown names
  }
  return MAT[key];
}
const colorOr = (role: ClayRole, name: string | undefined, fallback: THREE.MeshStandardMaterial) => (name ? paint(role, name) : fallback);

function applyPalette(mode: PaletteMode) {
  currentMode = mode;
  const p = PALETTES[mode] || PALETTES.clay;
  for (const [key, m] of Object.entries(MAT)) m.color.setHex(key in p ? p[key] : m.userData.clay);
  paintBatches();
  drawSlides();
}

/* ---------------------------------------------------------------- helpers */
const V = (x: number, y: number, z: number) => new THREE.Vector3(x, y, z);
const UP = V(0, 1, 0);
const deg = (d: number | undefined) => (d || 0) * Math.PI / 180;

function mesh(geo: THREE.BufferGeometry, material: THREE.Material | THREE.Material[], x = 0, y = 0, z = 0, parent: THREE.Object3D = root) {
  const m = new THREE.Mesh(geo, material);
  m.position.set(x, y, z);
  parent.add(m);
  return m;
}
function rod(a: THREE.Vector3, b: THREE.Vector3, r: number, material: THREE.Material, parent: THREE.Object3D, seg = 8) {
  const m = new THREE.Mesh(rodGeo(a, b, r, seg), material);
  parent.add(m);
  return m;
}
// a cylinder from a to b, baked into the geometry (so it can be merged)
function rodGeo(a: THREE.Vector3, b: THREE.Vector3, r: number, seg = 8) {
  const dir = new THREE.Vector3().subVectors(b, a);
  const g = new THREE.CylinderGeometry(r, r, dir.length(), seg);
  const q = new THREE.Quaternion().setFromUnitVectors(UP, dir.clone().normalize());
  g.applyMatrix4(new THREE.Matrix4().compose(a.clone().addScaledVector(dir, 0.5), q, V(1, 1, 1)));
  return g;
}
const at = <G extends THREE.BufferGeometry>(geo: G, x: number, y: number, z: number, rx = 0): G => {
  if (rx) geo.rotateX(rx);
  return geo.translate(x, y, z);
};
const noShadow = <O extends THREE.Object3D>(o: O): O => { o.traverse(c => { c.userData.noShadow = true; }); return o; };
function addTag(parent: THREE.Object3D, name: string, y: number, p: PropParams) {
  if (OPTS.tag === false) return;
  if (OPTS.tag) { const t = OPTS.tag(name, p); if (t) { t.position.set(0, y, 0); parent.add(t); TAGS.push(t); } return; }
  const div = document.createElement('div');
  div.className = 'tag';
  div.textContent = name;
  const label = new CSS2DObject(div);
  label.position.set(0, y, 0);
  parent.add(label);
  TAGS.push(label);
}

/* --------------------------------------------------------- instanced batches */
// Props that repeat a lot (chairs, the seated crowd) are collected here and drawn as one
// InstancedMesh per part. Items with a colour name get a per-instance colour.
let batches = new Map<string, Batch>();
const allBatches: Map<string, Batch>[] = [];   // every scene's batches, for recolouring
function batch(key: string, makeGeo: () => THREE.BufferGeometry, material: THREE.Material, role: ClayRole | null = null): Batch {
  if (!batches.has(key)) batches.set(key, { geo: makeGeo(), material, role, items: [] });
  return batches.get(key)!;
}
const crowdMat = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.55, metalness: 0, envMapIntensity: 0.3 });
function flushBatches() {
  for (const b of batches.values()) {
    const im = new THREE.InstancedMesh(b.geo, b.material, b.items.length);
    b.items.forEach((it, i) => im.setMatrixAt(i, it.m));
    if (b.role) im.setColorAt(0, new THREE.Color());
    im.frustumCulled = false;
    root.add(im);
    b.mesh = im;
  }
}
const tmpColor = new THREE.Color();
function paintBatches() {
  for (const b of allBatches.flatMap((m) => [...m.values()])) {
    if (!b.role || !b.mesh) continue;
    const role = b.role, im = b.mesh;
    b.items.forEach((it, i) => {
      tmpColor.setHex(currentMode === 'natural' ? paletteHex(it.color!) : CLAY_ROLE[role].hex);
      im.setColorAt(i, tmpColor);
    });
    im.instanceColor!.needsUpdate = true;
  }
}

/* ------------------------------------------------------------- the plinth */
type Pt = [number, number];
function arc(cx: number, cz: number, a0: number, a1: number, r: number, n = 18): Pt[] {
  const out: Pt[] = [];
  for (let i = 0; i <= n; i++) {
    const a = a0 + (a1 - a0) * i / n;
    out.push([cx + r * Math.cos(a), cz + r * Math.sin(a)]);
  }
  return out;
}
const roundedRect = (hx: number, hz: number, r: number, n = 18): Pt[] => [
  ...arc(hx - r, hz - r, 0, Math.PI / 2, r, n), ...arc(-hx + r, hz - r, Math.PI / 2, Math.PI, r, n),
  ...arc(-hx + r, -hz + r, Math.PI, 1.5 * Math.PI, r, n), ...arc(hx - r, -hz + r, 1.5 * Math.PI, 2 * Math.PI, r, n),
];
// shape space (x, y) <-> world (x, -z); extrusion depth becomes +y after rotateX(-90deg)
const toShape = (pts: Pt[]) => new THREE.Shape(pts.map(p => new THREE.Vector2(p[0], -p[1])));
function slab(pts: Pt[], depth: number, topY: number, materials: THREE.Material | THREE.Material[], bevel = 0) {
  const geo = new THREE.ExtrudeGeometry(toShape(pts), {
    depth: depth - 2 * bevel, bevelEnabled: bevel > 0,
    bevelThickness: bevel, bevelSize: bevel, bevelSegments: 3, curveSegments: 1,
  });
  geo.rotateX(-Math.PI / 2);
  geo.computeBoundingBox();
  geo.translate(0, topY - geo.boundingBox!.max.y, 0);
  return mesh(geo, materials);
}

const FLOOR_TOP = 0, SLAB_Y = -0.22, BASE_BOTTOM = -0.74;
let catcher: THREE.Mesh | undefined, VENUE: Venue, INDOOR: boolean;
const WATER_Y = -0.1;
// Palette name for the ground of the venue (the land top of the plinth).
const GROUND_COLOR: Record<string, string> = { floor: 'silver', carpet: 'stone', grass: 'grass', sand: 'sand', pavement: 'silver', gravel: 'stone', 'forest floor': 'leaf' };
let PLINTH = { hx: 7.5, hz: 7.5 };

// Clip the plinth outline to one side of a line: pts are clamped, which is exact for a convex outline.
const clampPts = (pts: Pt[], f: (p: Pt) => Pt) => pts.map(f).filter((q, i, a) => i === 0 || q[0] !== a[i - 1][0] || q[1] !== a[i - 1][1]);
function bandClamp(side: Side, d: number, inside: boolean) {
  const { hx, hz } = PLINTH;
  const c = { west: -hx + d, east: hx - d, north: -hz + d, south: hz - d }[side];
  const isX = side === 'west' || side === 'east', low = side === 'west' || side === 'north';
  // inside = the band along the edge; otherwise the rest
  const keepLow = inside ? low : !low;
  return ([x, z]: Pt): Pt => {
    let v = isX ? x : z;
    v = keepLow ? Math.min(v, c) : Math.max(v, c);
    return isX ? [v, z] : [x, v];
  };
}

function buildGround(layout: SceneLayout) {
  const size = layout.plinth.size;
  const hx = size[0] / 2, hz = size[1] / 2;
  PLINTH = { hx, hz };
  const outline = roundedRect(hx, hz, Math.min(1.3, hx / 3, hz / 3));
  slab(roundedRect(hx + 0.35, hz + 0.35, Math.min(1.55, hx / 3 + 0.25, hz / 3 + 0.25), 20), SLAB_Y - BASE_BOTTOM, SLAB_Y, MAT.base, 0.035);

  const edges = layout.edges || [];
  const groundName = VENUE.ground_color || GROUND_COLOR[VENUE.ground!] || 'silver';
  let land = outline;
  for (const e of edges.filter((e) => e.kind === 'water')) {
    const d = Math.min(e.depth_m || 3, (e.side === 'west' || e.side === 'east' ? hx : hz) * 1.2);
    slab(clampPts(outline, bandClamp(e.side, d, true)), WATER_Y - SLAB_Y, WATER_Y, [MAT.water, MAT.floorSide]);
    land = clampPts(land, bandClamp(e.side, d, false));
  }
  slab(land, FLOOR_TOP - SLAB_Y, FLOOR_TOP, [paint('surface', groundName), INDOOR ? MAT.floorSide : MAT.floorSideOutdoor]);

  // other edges: a strip of street or pavement, or a row of trees or bushes, on the land
  const rng = mulberry32(77);
  for (const e of edges) {
    const isX = e.side === 'west' || e.side === 'east', sign = (e.side === 'west' || e.side === 'north') ? -1 : 1;
    const half = isX ? hz : hx, edgeAt = (isX ? hx : hz) * sign;
    const along = (t: number, inset: number): Vec2 => isX ? [edgeAt - sign * inset, t] : [t, edgeAt - sign * inset];
    if (e.kind === 'street' || e.kind === 'building front') {
      const d = Math.min(e.depth_m || (e.kind === 'street' ? 2.4 : 1.4), half);
      const mat = e.kind === 'street' ? MAT.street : MAT.pavement;
      // No two faces of different colours in one plane, or they z-fight (flicker) as the camera moves: strips start
      // 1 mm above the ground (their sides at the plinth's edge would share the ground's side), and a building
      // front's pavement lies 4 mm above a street that crosses it at a corner.
      const top = FLOOR_TOP + (e.kind === 'street' ? 0.012 : 0.016);
      slab(clampPts(land, bandClamp(e.side, d, true)), top - FLOOR_TOP - 0.001, top, mat);
      if (e.kind === 'street') slab(clampPts(clampPts(land, bandClamp(e.side, d + 0.18, true)), bandClamp(e.side, d, false)), 0.059, FLOOR_TOP + 0.06, MAT.curb);
    } else if (e.kind === 'tree line' || e.kind === 'fence or hedge') {
      const step = e.kind === 'tree line' ? 1.5 : 0.75;
      for (let t = -half + 1.2; t <= half - 1.2; t += step + rng() * 0.5) {
        const [x, z] = along(t, (e.kind === 'tree line' ? 1.0 : 0.6) + rng() * 0.5);
        if (e.kind === 'tree line') PROPS[rng() < 0.5 ? 'roundTree' : 'conifer']({ at: [x, z], size: [0.7 + rng() * 0.45], seed: Math.floor(rng() * 1000) });
        else PROPS.bush({ at: [x, z], size: [0.8 + rng() * 0.3], seed: Math.floor(rng() * 1000) });
      }
    }
  }

  // "table" under the model: only catches shadows, plus a soft contact shadow
  if (!OPTS.table) return;
  catcher = mesh(new THREE.PlaneGeometry(120, 120), new THREE.ShadowMaterial({ opacity: 0.14 }), 0, BASE_BOTTOM - 0.002, 0);
  catcher.rotation.x = -Math.PI / 2;
  catcher.userData.noShadow = true;
  const c = document.createElement('canvas'); c.width = c.height = 256;
  const ctx = c.getContext('2d')!;
  ctx.fillStyle = '#000'; ctx.fillRect(0, 0, 256, 256);
  ctx.shadowColor = '#fff'; ctx.shadowBlur = 26; ctx.shadowOffsetX = 1000;
  const x = 42 - 1000, y = 42, w = 172, h = 172, r = 20;
  ctx.beginPath();
  ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
  ctx.fillStyle = '#fff'; ctx.fill();
  const contact = mesh(new THREE.PlaneGeometry(size[0] * 1.5, size[1] * 1.5),
    new THREE.MeshBasicMaterial({ color: 0x000000, alphaMap: new THREE.CanvasTexture(c), transparent: true, opacity: 0.2, depthWrite: false }),
    0, BASE_BOTTOM - 0.001, 0);
  contact.rotation.x = -Math.PI / 2;
  contact.userData.noShadow = true;
}

/* ---------------------------------------------------------------- people */
// The arm poses (POSES) are at the top of the module.
// Builds the figure as plain meshes tagged with their part (shirt, legs, skin, hair) and no material yet.
// lo: fewer segments, for the instanced crowd
function figure({ seated = false, seatH = 0.48, pose, hair = 'short', lo = false }: FigureParams): FigureBuild {
  const [armL, armR] = POSES[pose || (seated ? 'lap' : 'relaxed')];
  const n: Record<'torso' | 'head' | 'limb' | 'hand', [number, number]> = lo
    ? { torso: [4, 12], head: [16, 12], limb: [3, 8], hand: [8, 6] }
    : { torso: [6, 16], head: [24, 16], limb: [4, 12], hand: [12, 8] };
  const g = new THREE.Group();
  const part = (geo: THREE.BufferGeometry, p: Part, x: number, y: number, z: number, parent: THREE.Object3D = g) => {
    const m = new THREE.Mesh(geo); m.position.set(x, y, z); m.userData.part = p; parent.add(m); return m;
  };
  const hip = seated ? seatH : 0.86;
  const torso = part(new THREE.CapsuleGeometry(0.17, 0.36, ...n.torso), 'shirt', 0, hip + 0.25, 0);
  torso.scale.set(1, 1, 0.74);
  const headY = hip + 0.6 + 0.04 + 0.125;
  part(new THREE.SphereGeometry(0.125, ...n.head), 'skin', 0, headY, 0);
  if (hair === 'short' || hair === 'long') {
    const cap = part(new THREE.SphereGeometry(0.134, n.head[0], n.head[1] - 4, 0, Math.PI * 2, 0, Math.PI * 0.56), 'hair', 0, headY + 0.006, -0.008);
    cap.rotation.x = -0.42;
    if (hair === 'long') {
      const back = part(new THREE.CapsuleGeometry(0.1, 0.16, ...n.limb), 'hair', 0, headY - 0.13, -0.06);
      back.scale.set(1.15, 1, 0.6);
    }
  }
  const shoulderY = hip + 0.5;
  if (!seated) {
    for (const sx of [-0.09, 0.09]) part(new THREE.CapsuleGeometry(0.075, 0.62, ...n.limb), 'legs', sx, 0.39, 0);
  } else {
    for (const sx of [-0.095, 0.095]) {
      const thigh = part(new THREE.CapsuleGeometry(0.076, 0.34, ...n.limb), 'legs', sx, hip + 0.04, 0.2);
      thigh.rotation.x = Math.PI / 2;
      const L = Math.max(0.05, hip + 0.04 - 0.14);
      part(new THREE.CapsuleGeometry(0.068, L, ...n.limb), 'legs', sx, (hip + 0.04) / 2, 0.42);
    }
  }
  const hands = {} as Record<'L' | 'R', Hand>;
  for (const [side, a, key] of [[1, armL, 'L'], [-1, armR, 'R']] as const) {
    const [pitch, spread, bend] = a;
    const shoulder = new THREE.Group();
    shoulder.position.set(side * 0.235, shoulderY, 0);
    shoulder.rotation.set(pitch, 0, spread * side);
    g.add(shoulder);
    part(new THREE.CapsuleGeometry(0.056, 0.2, ...n.limb), 'shirt', 0, -0.145, 0, shoulder);
    const elbow = new THREE.Group();
    elbow.position.y = -0.29;
    elbow.rotation.x = -bend;
    shoulder.add(elbow);
    part(new THREE.CapsuleGeometry(0.05, 0.17, ...n.limb), 'shirt', 0, -0.125, 0, elbow);
    part(new THREE.SphereGeometry(0.048, ...n.hand), 'skin', 0, -0.275, 0, elbow);
    const grip = new THREE.Group(); grip.position.y = -0.3; elbow.add(grip);       // aligned with forearm
    const up = new THREE.Group(); up.rotation.x = bend - pitch; grip.add(up);      // roughly world-upright
    hands[key] = { grip, up, shoulder };
  }
  return { g, hands, headY };
}
// The same figure merged into one geometry per part, for the instanced crowd.
function figureGeometries(opts: FigureParams) {
  const { g } = figure(opts);
  g.updateMatrixWorld(true);
  const lists: Partial<Record<Part, THREE.BufferGeometry[]>> = {};
  g.traverse((o) => {
    const m = o as THREE.Mesh;
    if (!m.isMesh) return;
    (lists[m.userData.part as Part] ||= []).push(m.geometry.clone().applyMatrix4(m.matrixWorld));
  });
  const out: Partial<Record<Part, THREE.BufferGeometry>> = {};
  for (const [k, list] of Object.entries(lists)) out[k as Part] = mergeGeometries(list);
  return out;
}
const figCache = new Map<string, Partial<Record<Part, THREE.BufferGeometry>>>();
function figGeo(key: string, opts: FigureParams) {
  if (!figCache.has(key)) figCache.set(key, figureGeometries(opts));
  return figCache.get(key)!;
}

/* =====================================================================
   PROPS: the prop library. Each builder takes one LAYOUT entry and builds it.
   Generic types only, so a generated layout of any venue can use them.
   ===================================================================== */
let ANCHORS: Record<string, { top: number }> = {};   // id -> { top } for props others can stand on
let SEATS: Record<string, SeatAt> = {};     // seat-block id -> (row, col) -> { x, z, yaw }
let RESERVED = new Set<string>();   // "block:row:col" seats taken by named people
function baseY(p: { on?: string; y?: number }) {
  if (!p.on) return p.y || 0;
  const a = ANCHORS[p.on];
  if (!a) throw new Error('Unknown anchor: ' + p.on);
  return a.top;
}
function place(p: PropParams, parent: THREE.Object3D = root) {
  const g = new THREE.Group();
  g.position.set(p.at[0], baseY(p), p.at[1]);
  g.rotation.y = deg(p.rot);
  parent.add(g);
  return g;
}

// Seat positions of a seatBlock. Local x: col 0 is the far left as seen by the seated people; local z: row 0 is the front.
function seatBlockSeats(p: PropParams, y0 = 0): SeatAt {
  const { cols = 1, rows = 1, pitch: [px, pz] = [0.58, 0.9] } = p;
  const yaw = deg(p.rot), cos = Math.cos(yaw), sin = Math.sin(yaw);
  return (r, c) => {
    const lx = ((cols - 1) / 2 - c) * px, lz = ((rows - 1) / 2 - r) * pz;
    return { x: p.at[0] + lx * cos + lz * sin, z: p.at[1] - lx * sin + lz * cos, y: y0, yaw };
  };
}

// One chair, as merged geometry (white shell + metal legs); used by seatBlock and chair.
const chairGeo = {
  shell: () => mergeGeometries([
    at(new RoundedBoxGeometry(0.44, 0.04, 0.42, 2, 0.015), 0, 0.45, 0.01),
    at(new RoundedBoxGeometry(0.42, 0.3, 0.035, 2, 0.015), 0, 0.72, -0.21, -0.14),
  ]),
  legs: () => mergeGeometries([
    ...[[-1, -1], [1, -1], [-1, 1], [1, 1]].map(([sx, sz]) => rodGeo(V(sx * 0.2, 0.44, sz * 0.18), V(sx * 0.23, 0, sz * 0.22), 0.011, 6)),
    rodGeo(V(-0.17, 0.44, -0.19), V(-0.17, 0.62, -0.22), 0.01, 6),
    rodGeo(V(0.17, 0.44, -0.19), V(0.17, 0.62, -0.22), 0.01, 6),
  ]),
};
// no skin colour and no hair: every figure is the plain grey model, only clothes have colours
const FIGURE_SKIN = 'silver', FIGURE_HAIR = 'stone';
const CROWD = {
  shirts: ['blue', 'green', 'coral', 'yellow', 'plum', 'teal', 'orange', 'red', 'azure',
           'charcoal', 'charcoal', 'graphite', 'graphite', 'paper', 'paper', 'stone', 'denim', 'sand', 'pine', 'bark'],
  legs: ['denim', 'denim', 'charcoal', 'charcoal', 'graphite', 'sand', 'stone', 'bark'],
  skins: [FIGURE_SKIN],
  hairColors: [FIGURE_HAIR],
  hair: ['none'] as Hair[],
  poses: ['lap', 'lap', 'lap', 'folded', 'folded', 'chin'],
};

// size as an array (most types) or a number (plant, round table): see PropParams.
const arr = (p: PropParams) => p.size as number[];

const PROPS: Record<string, PropBuilder> = {
  // A box: stage tiers, platforms, plinths, crates.  size: [w, h, d]
  block(p) {
    const g = place(p);
    const [w, h, d] = arr(p);
    mesh(new RoundedBoxGeometry(w, h, d, 2, Math.min(0.03, h / 3)), colorOr('surface', p.color, MAT.block), 0, h / 2, 0, g);
    if (p.id) ANCHORS[p.id] = { top: g.position.y + h };
    return g;
  },

  // Rows of chairs facing `rot`. seated: 'all' fills every seat not taken by a named person.
  seatBlock(p) {
    const { cols, rows } = p as Required<Pick<PropParams, 'cols' | 'rows'>>;
    const yaw = deg(p.rot);
    const seatAt = seatBlockSeats(p, baseY(p));
    SEATS[p.id!] = seatAt;
    const shell = batch('chair.shell', chairGeo.shell, MAT.chairShell);
    const legs = batch('chair.legs', chairGeo.legs, MAT.chairLegs);
    const rng = mulberry32(p.seed || 1);
    const pick = <T,>(list: T[]) => list[Math.floor(rng() * list.length)];
    const o = new THREE.Object3D();
    for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
      const s = seatAt(r, c);
      o.position.set(s.x, s.y, s.z); o.rotation.set(0, yaw, 0); o.scale.setScalar(1); o.updateMatrix();
      shell.items.push({ m: o.matrix.clone() });
      legs.items.push({ m: o.matrix.clone() });
      if (p.seated !== 'all' || RESERVED.has(`${p.id}:${r}:${c}`)) continue;
      // a seated person: random pose, hair, colours, slight turn and size
      const pose = pick(CROWD.poses), hair = pick(CROWD.hair);
      const geo = figGeo('seated.' + pose, { seated: true, pose, hair: 'none', lo: true });
      const hairGeo = hair === 'none' ? null : figGeo('hair.' + hair, { seated: true, hair, lo: true });
      o.rotation.y = yaw + (rng() - 0.5) * 0.3;
      o.scale.setScalar(0.94 + rng() * 0.12);
      o.translateZ(-0.05);
      o.updateMatrix();
      const m = o.matrix.clone();
      batch('crowd.shirt.' + pose, () => geo.shirt!, crowdMat, 'figure').items.push({ m, color: pick(CROWD.shirts) });
      batch('crowd.skin.' + pose, () => geo.skin!, crowdMat, 'figure').items.push({ m, color: pick(CROWD.skins) });
      batch('crowd.legs', () => geo.legs!, crowdMat, 'figure').items.push({ m, color: pick(CROWD.legs) });
      if (hairGeo) batch('crowd.hair.' + hair, () => hairGeo.hair!, crowdMat, 'hair').items.push({ m, color: pick(CROWD.hairColors) });
    }
  },

  // A single chair (same model as in seatBlock)
  chair(p) {
    const g = place(p);
    mesh(chairGeo.shell(), MAT.chairShell, 0, 0, 0, g);
    mesh(chairGeo.legs(), MAT.chairLegs, 0, 0, 0, g);
    return g;
  },

  // A person sitting, either at a seat of a seatBlock (seat: [block, row, col]) or at `at`.
  personSeated(p) {
    let g;
    if (p.seat) {
      const s = SEATS[p.seat[0]](p.seat[1], p.seat[2]);
      g = new THREE.Group();
      g.position.set(s.x, s.y, s.z);
      g.rotation.y = s.yaw;
      g.translateZ(-0.05);
      root.add(g);
    } else g = place(p);
    return dressPerson(g, figure({ seated: true, seatH: p.seatH || 0.48, pose: p.pose, hair: p.hair }), p);
  },
  personStanding(p) {
    return dressPerson(place(p), figure({ seated: false, pose: p.pose, hair: p.hair }), p);
  },

  // Speaker's desk: slim body, sloped top, small mic
  lectern(p) {
    const g = place(p);
    mesh(new RoundedBoxGeometry(0.6, 0.06, 0.46, 2, 0.02), MAT.lectern, 0, 0.03, 0, g);
    mesh(new RoundedBoxGeometry(0.5, 0.98, 0.36, 2, 0.03), MAT.lectern, 0, 0.53, 0.02, g);
    const top = mesh(new RoundedBoxGeometry(0.62, 0.05, 0.48, 2, 0.02), MAT.lectern, 0, 1.06, 0, g);
    top.rotation.x = -0.22;
    rod(V(0.16, 1.09, -0.02), V(0.1, 1.3, -0.14), 0.008, MAT.screenFrame, g, 6);
    mesh(new THREE.SphereGeometry(0.02, 10, 8), MAT.screenFrame, 0.1, 1.31, -0.15, g);
    return g;
  },

  // Big display on a floor stand.  size: [w, h] of the display.  slide: { title, subtitle }
  screen(p) {
    const g = place(p);
    const [w, h] = arr(p) || [2.2, 1.24];
    const y = 0.78 + h / 2;
    mesh(new RoundedBoxGeometry(w + 0.06, h + 0.06, 0.07, 2, 0.02), MAT.screenFrame, 0, y, 0, g);
    const tex = slideTexture(p.slide || {});
    const disp = mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ map: tex, toneMapped: false }), 0, y, 0.037, g);
    disp.userData.castNone = true;
    for (const sx of [-0.32, 0.32]) {
      mesh(new THREE.BoxGeometry(0.06, y, 0.04), MAT.screenStand, sx * w / 1.3, y / 2, -0.06, g);
      mesh(new RoundedBoxGeometry(0.08, 0.04, 0.7, 1, 0.015), MAT.screenStand, sx * w / 1.3, 0.02, 0.05, g);
    }
    return g;
  },

  // Tall column speaker on a bass unit
  speakerColumn(p) {
    const g = place(p);
    mesh(new RoundedBoxGeometry(0.44, 0.62, 0.5, 2, 0.03), MAT.speaker, 0, 0.31, 0, g);
    mesh(new THREE.BoxGeometry(0.34, 0.4, 0.01), MAT.speakerGrille, 0, 0.33, 0.252, g);
    mesh(new THREE.CylinderGeometry(0.018, 0.018, 0.3, 8), MAT.speaker, 0, 0.77, 0, g);
    mesh(new RoundedBoxGeometry(0.12, 1.55, 0.13, 2, 0.02), MAT.speaker, 0, 0.92 + 0.775, 0, g);
    return g;
  },

  // Sofa.  size: [w, d]
  sofa(p) {
    const g = place(p);
    const [w, d] = arr(p) || [2.0, 0.85];
    const m = colorOr('fabric', p.color, MAT.sofa);
    mesh(new RoundedBoxGeometry(w, 0.2, d, 2, 0.04), m, 0, 0.2, 0, g);
    for (const s of [-1, 1]) mesh(new RoundedBoxGeometry(w / 2 - 0.15, 0.13, d - 0.22, 2, 0.05), m, s * (w / 4 - 0.035), 0.36, 0.08, g);
    const back = mesh(new RoundedBoxGeometry(w - 0.06, 0.42, 0.22, 2, 0.07), m, 0, 0.52, -d / 2 + 0.12, g);
    back.rotation.x = -0.1;
    for (const s of [-1, 1]) {
      mesh(new RoundedBoxGeometry(0.17, 0.4, d, 2, 0.06), m, s * (w / 2 - 0.085), 0.4, 0, g);
      for (const z of [-1, 1]) mesh(new THREE.CylinderGeometry(0.022, 0.018, 0.1, 8), MAT.sofaLegs, s * (w / 2 - 0.1), 0.05, z * (d / 2 - 0.1), g);
    }
    return g;
  },

  // Small shell armchair on thin legs
  loungeChair(p) {
    const g = place(p);
    const m = colorOr('fabric', p.color, MAT.loungeSeat);
    mesh(new RoundedBoxGeometry(0.58, 0.1, 0.52, 2, 0.04), m, 0, 0.4, 0.02, g);
    const shell = mesh(new THREE.CylinderGeometry(0.32, 0.29, 0.36, 24, 1, true, Math.PI * 0.4, Math.PI * 1.2), m, 0, 0.6, 0, g);
    shell.scale.set(1, 1, 0.9);
    for (const [sx, sz] of [[-1, -1], [1, -1], [-1, 1], [1, 1]]) rod(V(sx * 0.2, 0.36, sz * 0.17), V(sx * 0.25, 0, sz * 0.22), 0.012, MAT.chrome, g, 6);
    return g;
  },

  // Table. shape: 'round' (size = radius) or 'rect' (size = [w, d]); height in metres
  table(p) {
    const g = place(p);
    const h = p.height || 0.75, top = colorOr('surface', p.color, MAT.tableTop);
    if (p.shape === 'round') {
      const r = (p.size as number) || 0.3;
      mesh(new THREE.CylinderGeometry(r, r, 0.03, 32), top, 0, h - 0.015, 0, g);
      mesh(new THREE.CylinderGeometry(0.018, 0.018, h - 0.03, 8), MAT.tableLegs, 0, (h - 0.03) / 2, 0, g);
      mesh(new THREE.CylinderGeometry(r * 0.65, r * 0.7, 0.02, 28), MAT.tableLegs, 0, 0.01, 0, g);
    } else {
      const [w, d] = arr(p) || [1.2, 0.6];
      mesh(new RoundedBoxGeometry(w, 0.035, d, 2, 0.012), top, 0, h - 0.0175, 0, g);
      for (const [sx, sz] of [[-1, -1], [1, -1], [-1, 1], [1, 1]]) {
        mesh(new THREE.CylinderGeometry(0.016, 0.016, h - 0.035, 8), MAT.tableLegs, sx * (w / 2 - 0.05), (h - 0.035) / 2, sz * (d / 2 - 0.05), g);
      }
    }
    if (p.id) ANCHORS[p.id] = { top: g.position.y + h };
    return g;
  },
  sideTable(p) { return PROPS.table({ shape: 'round', size: 0.24, height: 0.48, ...p }); },
  highTable(p) { return PROPS.table({ shape: 'rect', size: [1.2, 0.6], height: 1.05, ...p }); },

  // Open laptop; rot 0 means the screen faces +z
  laptop(p) {
    const g = place(p);
    mesh(new RoundedBoxGeometry(0.33, 0.018, 0.23, 1, 0.006), MAT.laptop, 0, 0.009, 0, g);
    const lid = new THREE.Group(); lid.position.set(0, 0.018, -0.11); lid.rotation.x = -0.32; g.add(lid);
    mesh(new RoundedBoxGeometry(0.33, 0.22, 0.012, 1, 0.005), MAT.laptop, 0, 0.11, 0, lid);
    mesh(new THREE.PlaneGeometry(0.29, 0.18), MAT.laptopScreen, 0, 0.11, 0.0065, lid);
    return g;
  },

  // Potted plant with big monstera-style leaves.  size scales it (1 = about 1.5 m)
  plant(p) {
    const g = place(p);
    g.scale.setScalar((p.size as number) || 1);
    const rng = mulberry32(p.seed || 5);
    mesh(new THREE.CylinderGeometry(0.21, 0.17, 0.42, 20), colorOr('surface', p.potColor, MAT.pot), 0, 0.21, 0, g);
    const leafGeo = new THREE.CircleGeometry(0.2, 9);
    leafGeo.scale(1, 1.3, 1);
    leafGeo.translate(0, 0.22, 0);   // leaf grows out from its stem end
    const n = 11;
    for (let i = 0; i < n; i++) {
      const a = i * 2.4 + rng() * 0.6, k = i / n;
      const h = 0.62 + k * 0.85 + rng() * 0.12, r = 0.16 + (1 - k) * 0.32 + rng() * 0.08;
      const tip = V(Math.cos(a) * r, h, Math.sin(a) * r);
      rod(V(Math.cos(a) * 0.04, 0.4, Math.sin(a) * 0.04), tip, 0.011, MAT.plantStem, g, 5);
      const leaf = mesh(leafGeo, colorOr('surface', p.leafColor, MAT.plantLeaf), tip.x, tip.y, tip.z, g);
      leaf.rotation.order = 'YXZ';
      leaf.rotation.set(-0.5 - (1 - k) * 0.7 - rng() * 0.3, Math.PI / 2 - a, 0);
    }
    return g;
  },

  // Sign on a pole with a QR panel
  signStand(p) {
    const g = place(p);
    mesh(new THREE.CylinderGeometry(0.17, 0.19, 0.025, 28), MAT.signPole, 0, 0.0125, 0, g);
    mesh(new THREE.CylinderGeometry(0.013, 0.013, 1.12, 8), MAT.signPole, 0, 0.58, 0, g);
    const panel = new THREE.Group(); panel.position.set(0, 1.3, 0.02); panel.rotation.x = -0.12; g.add(panel);
    mesh(new RoundedBoxGeometry(0.34, 0.46, 0.02, 1, 0.006), MAT.signPanel, 0, 0, 0, panel);
    const qr = mesh(new THREE.PlaneGeometry(0.24, 0.24), new THREE.MeshStandardMaterial({ map: qrTexture(), roughness: 0.8, envMapIntensity: 0.3 }), 0, -0.04, 0.0105, panel);
    qr.userData.castNone = true;
    return g;
  },

  /* ---------------- shops and cafés ---------------- */
  // Small round café table with folding chairs around it.  chairs: number (default 2), color: table colour
  bistroTable(p) {
    const g = place(p);
    const top = colorOr('surface', p.color, MAT.bistro);
    mesh(new THREE.CylinderGeometry(0.3, 0.3, 0.025, 28), top, 0, 0.73, 0, g);
    mesh(new THREE.CylinderGeometry(0.018, 0.018, 0.7, 8), MAT.metalDark, 0, 0.37, 0, g);
    mesh(new THREE.CylinderGeometry(0.2, 0.22, 0.02, 20), MAT.metalDark, 0, 0.01, 0, g);
    const n = p.chairs ?? 2;
    for (let i = 0; i < n; i++) {
      const a = (i / n) * Math.PI * 2 + 0.3;
      const c = new THREE.Group(); c.position.set(Math.sin(a) * 0.55, 0, Math.cos(a) * 0.55); c.rotation.y = a + Math.PI; g.add(c);
      mesh(new RoundedBoxGeometry(0.38, 0.025, 0.36, 1, 0.01), top, 0, 0.45, 0, c);
      for (let k = 0; k < 3; k++) mesh(new THREE.BoxGeometry(0.36, 0.04, 0.012), top, 0, 0.6 + k * 0.08, -0.18, c);
      for (const [sx, sz] of [[-1, -1], [1, -1], [-1, 1], [1, 1]]) rod(V(sx * 0.16, 0.44, sz * 0.15), V(sx * 0.19, 0, sz * 0.19), 0.009, MAT.metalDark, c, 6);
      rod(V(-0.17, 0.44, -0.17), V(-0.17, 0.86, -0.19), 0.009, MAT.metalDark, c, 6);
      rod(V(0.17, 0.44, -0.17), V(0.17, 0.86, -0.19), 0.009, MAT.metalDark, c, 6);
    }
    return g;
  },

  // Shop or bakery counter with a glass display case of pastries.  size: [w, h, d]
  counter(p) {
    const g = place(p);
    const [w, h, d] = arr(p) || [2.4, 1.0, 0.6];
    mesh(new RoundedBoxGeometry(w, h, d, 2, 0.02), colorOr('surface', p.color, MAT.counter), 0, h / 2, 0, g);
    mesh(new RoundedBoxGeometry(w * 0.7, 0.3, d * 0.8, 1, 0.01), MAT.glass, -w * 0.12, h + 0.15, 0, g);
    const rng = mulberry32(p.seed || 9);
    for (let i = 0; i < Math.floor(w * 5); i++) {
      const pc = mesh(new THREE.CapsuleGeometry(0.035, 0.07, 3, 8), rng() < 0.5 ? MAT.pastry : MAT.bread,
        -w * 0.12 + (rng() - 0.5) * w * 0.62, h + 0.04, (rng() - 0.5) * d * 0.55, g);
      pc.rotation.set(0, rng() * 3, Math.PI / 2);
    }
    // till
    mesh(new RoundedBoxGeometry(0.22, 0.14, 0.2, 1, 0.02), MAT.metalDark, w * 0.36, h + 0.07, 0, g);
    return g;
  },

  // Free-standing shelves with bread loaves or goods (the wall behind is never shown).  size: [w, h, d]
  wallShelf(p) {
    const g = place(p);
    const [w, h, d] = arr(p) || [2.0, 1.8, 0.35];
    const m = colorOr('surface', p.color, MAT.wood);
    for (const sx of [-1, 1]) mesh(new THREE.BoxGeometry(0.04, h, d), m, sx * (w / 2 - 0.02), h / 2, 0, g);
    const rng = mulberry32(p.seed || 3);
    const levels = Math.max(2, Math.round(h / 0.45));
    for (let k = 0; k < levels; k++) {
      const y = 0.08 + k * (h - 0.12) / (levels - 1);
      mesh(new THREE.BoxGeometry(w, 0.03, d), m, 0, y, 0, g);
      if (k === levels - 1) continue;
      for (let x = -w / 2 + 0.16; x < w / 2 - 0.12; x += 0.2 + rng() * 0.08) {
        const loaf = mesh(new THREE.SphereGeometry(0.09, 12, 8), MAT.bread, x, y + 0.07, (rng() - 0.5) * d * 0.3, g);
        loaf.scale.set(1.2, 0.7, 0.9);
      }
    }
    return g;
  },

  // Shop front as a low strip: sill, window frames and a door gap, nothing above size[1].  size: [w, h]
  shopWindow(p) {
    const g = place(p);
    const [w, h] = arr(p) || [4, 1.0];
    const m = colorOr('surface', p.color, MAT.wood);
    mesh(new THREE.BoxGeometry(w, 0.35, 0.18), MAT.pavement, 0, 0.175, 0, g);
    mesh(new THREE.BoxGeometry(w, 0.05, 0.22), m, 0, 0.37, 0, g);
    const door = -w / 2 + 0.9;
    for (let x = -w / 2; x <= w / 2 + 1e-6; x += w / Math.max(2, Math.round(w / 1.2))) {
      mesh(new THREE.BoxGeometry(0.06, h, 0.08), m, x, h / 2, 0, g);
    }
    mesh(new THREE.BoxGeometry(w - 1.1, h - 0.42, 0.02), MAT.glass, 0.55, 0.4 + (h - 0.42) / 2, 0, g);   // top under the frames' tops (no shared plane)
    mesh(new THREE.BoxGeometry(0.9, 0.02, 0.6), MAT.pavement, door, 0.01, 0.3, g);
    return g;
  },

  // Bar stool
  barStool(p) {
    const g = place(p);
    mesh(new THREE.CylinderGeometry(0.18, 0.18, 0.05, 20), colorOr('surface', p.color, MAT.wood), 0, 0.75, 0, g);
    mesh(new THREE.CylinderGeometry(0.02, 0.02, 0.73, 8), MAT.metalDark, 0, 0.37, 0, g);
    const ring = mesh(new THREE.TorusGeometry(0.15, 0.01, 6, 20), MAT.metalDark, 0, 0.3, 0, g); ring.rotation.x = Math.PI / 2;
    mesh(new THREE.CylinderGeometry(0.2, 0.22, 0.02, 20), MAT.metalDark, 0, 0.01, 0, g);
    return g;
  },

  // A-frame chalkboard sign on the pavement
  aFrameSign(p) {
    const g = place(p);
    for (const s of [-1, 1]) {
      const b = mesh(new RoundedBoxGeometry(0.5, 0.8, 0.03, 1, 0.01), MAT.board, 0, 0.4, s * 0.12, g);
      b.rotation.x = s * 0.2;
      const f = mesh(new THREE.BoxGeometry(0.54, 0.84, 0.02), MAT.wood, 0, 0.4, s * 0.13, g); f.rotation.x = s * 0.2; f.scale.set(1, 1, 0.5);
    }
    return g;
  },

  // Planter box with a bush.  size: [w, d]
  planter(p) {
    const g = place(p);
    const [w, d] = arr(p) || [1.0, 0.4];
    mesh(new RoundedBoxGeometry(w, 0.4, d, 1, 0.02), colorOr('surface', p.color, MAT.wood), 0, 0.2, 0, g);
    for (let x = -w / 2 + 0.2; x < w / 2; x += 0.3) mesh(new THREE.IcosahedronGeometry(0.18, 1), MAT.bush, x, 0.5, 0, g);
    return g;
  },

  // Rubbish bin
  bin(p) {
    const g = place(p);
    mesh(new THREE.CylinderGeometry(0.2, 0.18, 0.8, 16), colorOr('surface', p.color, MAT.bin), 0, 0.4, 0, g);
    mesh(new THREE.CylinderGeometry(0.21, 0.21, 0.04, 16), MAT.metalDark, 0, 0.82, 0, g);
    return g;
  },

  /* ---------------- outdoor ---------------- */
  // Round charcoal kettle grill
  kettleGrill(p) {
    const g = place(p);
    const by = 0.78, m = colorOr('surface', p.color, MAT.grillMetal);
    mesh(new THREE.SphereGeometry(0.3, 32, 12, 0, Math.PI * 2, Math.PI / 2, Math.PI / 2), m, 0, by, 0, g);
    const rim = mesh(new THREE.TorusGeometry(0.3, 0.012, 6, 40), m, 0, by, 0, g); rim.rotation.x = Math.PI / 2;
    mesh(new THREE.CylinderGeometry(0.285, 0.285, 0.01, 32), MAT.ember, 0, by - 0.03, 0, g);
    for (let i = 0; i < 3; i++) {
      const a = i * Math.PI * 2 / 3 + 0.4;
      rod(V(Math.cos(a) * 0.2, by - 0.24, Math.sin(a) * 0.2), V(Math.cos(a) * 0.34, 0.03, Math.sin(a) * 0.34), 0.016, MAT.grillDark, g);
    }
    mesh(new THREE.CylinderGeometry(0.2, 0.2, 0.012, 24), MAT.grillDark, 0, 0.2, 0, g);
    const lid = mesh(new THREE.SphereGeometry(0.3, 32, 12, 0, Math.PI * 2, 0, Math.PI / 2), m, 0.34, by - 0.08, 0.02, g);
    lid.rotation.set(0.12, 0, -Math.PI / 2 + 0.12);
    return g;
  },

  // Wooden picnic table with attached benches
  picnicTable(p) {
    const g = place(p);
    const m = colorOr('surface', p.color, MAT.wood);
    mesh(new RoundedBoxGeometry(2.0, 0.06, 0.82, 2, 0.02), m, 0, 0.74, 0, g);
    for (const sz of [-0.62, 0.62]) mesh(new RoundedBoxGeometry(2.0, 0.05, 0.28, 2, 0.018), m, 0, 0.44, sz, g);
    for (const sx of [-0.72, 0.72]) {
      for (const s of [-1, 1]) rod(V(sx, 0, s * 0.62), V(sx, 0.715, s * 0.17), 0.035, m, g, 6);
      mesh(new THREE.BoxGeometry(0.07, 0.05, 1.5), m, sx, 0.39, 0, g);
    }
    if (p.id) ANCHORS[p.id] = { top: g.position.y + 0.77 };
    return g;
  },

  // Folding camping chair.  color: fabric
  campingChair(p) {
    const g = place(p);
    const f = colorOr('fabric', p.color, MAT.fabric);
    const seat = mesh(new RoundedBoxGeometry(0.5, 0.035, 0.44, 2, 0.012), f, 0, 0.4, 0, g); seat.rotation.x = -0.07;
    const back = mesh(new RoundedBoxGeometry(0.5, 0.52, 0.03, 2, 0.012), f, 0, 0.7, -0.25, g); back.rotation.x = -0.2;
    for (const s of [-1, 1]) {
      const sx = s * 0.27;
      rod(V(sx, 0, -0.24), V(sx, 0.6, 0.2), 0.013, MAT.metalDark, g);
      rod(V(sx, 0, 0.22), V(sx, 0.6, -0.22), 0.013, MAT.metalDark, g);
      mesh(new RoundedBoxGeometry(0.05, 0.025, 0.44, 1, 0.008), f, s * 0.29, 0.61, -0.01, g);
    }
    return g;
  },

  // Cool box
  cooler(p) {
    const g = place(p);
    mesh(new RoundedBoxGeometry(0.62, 0.34, 0.4, 3, 0.04), colorOr('surface', p.color, MAT.cooler), 0, 0.17, 0, g);
    mesh(new RoundedBoxGeometry(0.65, 0.08, 0.43, 3, 0.03), MAT.signPanel, 0, 0.375, 0, g);
    return g;
  },

  // Picnic blanket.  size: [w, d]
  blanket(p) {
    const g = place(p);
    const [w, d] = arr(p) || [1.8, 1.4];
    mesh(new RoundedBoxGeometry(w, 0.024, d, 2, 0.01), colorOr('fabric', p.color, MAT.blanket), 0, 0.012, 0, g);
    if (p.id) ANCHORS[p.id] = { top: g.position.y + 0.024 };
    return g;
  },

  // Park bench
  bench(p) {
    const g = place(p);
    const m = colorOr('surface', p.color, MAT.wood);
    for (let k = 0; k < 3; k++) mesh(new THREE.BoxGeometry(1.6, 0.03, 0.12), m, 0, 0.45, -0.15 + k * 0.14, g);
    for (let k = 0; k < 2; k++) { const b = mesh(new THREE.BoxGeometry(1.6, 0.1, 0.03), m, 0, 0.65 + k * 0.14, -0.24, g); b.rotation.x = -0.15; }
    for (const sx of [-0.7, 0.7]) {
      rod(V(sx, 0, 0.15), V(sx, 0.44, 0.12), 0.02, MAT.metalDark, g, 6);
      rod(V(sx, 0, -0.2), V(sx, 0.85, -0.27), 0.02, MAT.metalDark, g, 6);
    }
    return g;
  },

  // Standing sun umbrella.  color: canopy
  parasol(p) {
    const g = place(p);
    mesh(new THREE.CylinderGeometry(0.2, 0.24, 0.08, 16), MAT.metalDark, 0, 0.04, 0, g);
    mesh(new THREE.CylinderGeometry(0.02, 0.02, 2.2, 8), MAT.metalDark, 0, 1.1, 0, g);
    mesh(new THREE.ConeGeometry(1.2, 0.45, 8, 1, true), colorOr('fabric', p.color, MAT.parasol), 0, 2.1, 0, g);
    return g;
  },

  // Parked bicycle; rot 0 means it points along +z (front wheel south), like every other prop
  bicycle(p) {
    const outer = place(p);
    const g = new THREE.Group(); g.rotation.y = -Math.PI / 2; outer.add(g);
    const fm = colorOr('surface', p.color, MAT.bikeFrame);
    for (const x of [-0.5, 0.5]) mesh(new THREE.TorusGeometry(0.33, 0.025, 8, 28), MAT.tire, x, 0.35, 0, g);
    const bb = V(-0.05, 0.32, 0), seat = V(-0.18, 0.85, 0), head = V(0.38, 0.85, 0);
    for (const [a, b] of [[V(-0.5, 0.35, 0), bb], [bb, seat], [seat, head], [bb, head], [head, V(0.5, 0.35, 0)], [V(-0.5, 0.35, 0), seat]]) rod(a, b, 0.018, fm, g, 6);
    mesh(new RoundedBoxGeometry(0.2, 0.04, 0.09, 1, 0.015), MAT.tire, -0.2, 0.89, 0, g);
    rod(V(0.4, 0.95, -0.24), V(0.4, 0.95, 0.24), 0.015, MAT.metalDark, g, 6);
    rod(head, V(0.4, 0.95, 0), 0.016, fm, g, 6);
    // lean on the stand
    g.rotation.z = 0.06;   // leaning on its stand
    return outer;
  },

  // Deciduous tree.  size: [scale], 1 = about 3 m
  roundTree(p) {
    const g = place(p);
    const rng = mulberry32(p.seed || Math.round((p.at[0] * 31 + p.at[1] * 17) * 100));
    g.scale.setScalar(1.6 * ((p.size && arr(p)[0]) || 1)); g.rotation.y = rng() * 6.28;
    mesh(new THREE.CylinderGeometry(0.07, 0.1, 1.25, 7), MAT.trunk, 0, 0.62, 0, g);
    const c1 = mesh(new THREE.IcosahedronGeometry(0.82, 1), colorOr('surface', p.color, MAT.treeRound), 0, 1.8, 0, g); c1.scale.set(1, 1.08, 1);
    mesh(new THREE.IcosahedronGeometry(0.5, 1), colorOr('surface', p.color, MAT.treeRound), 0.42, 1.42, 0.25, g);
    return g;
  },

  // Conifer.  size: [scale]
  conifer(p) {
    const g = place(p);
    const rng = mulberry32(p.seed || 5);
    g.scale.setScalar(1.6 * ((p.size && arr(p)[0]) || 1)); g.rotation.y = rng() * 6.28;
    mesh(new THREE.CylinderGeometry(0.07, 0.1, 0.6, 7), MAT.trunk, 0, 0.3, 0, g);
    for (const [r, h, y] of [[0.78, 1.1, 0.95], [0.6, 0.96, 1.5], [0.4, 0.82, 2.02]]) mesh(new THREE.ConeGeometry(r, h, 7), MAT.treeConifer, 0, y, 0, g);
    return g;
  },

  // Bush.  size: [scale]
  bush(p) {
    const g = place(p);
    g.scale.setScalar((p.size && arr(p)[0]) || 1);
    for (const [bx, by, bz, r] of [[0, 0.26, 0, 0.34], [0.3, 0.2, 0.1, 0.24], [-0.22, 0.18, 0.16, 0.22]]) mesh(new THREE.IcosahedronGeometry(r, 1), MAT.bush, bx, by, bz, g);
    return g;
  },

  // Rock.  size: [scale]
  rock(p) {
    const g = place(p);
    const s = (p.size && arr(p)[0]) || 0.4, rng = mulberry32(p.seed || 11);
    const m = mesh(new THREE.IcosahedronGeometry(1, 0), MAT.rock, 0, s * 0.12, 0, g);
    m.scale.set(s * (1.1 + rng() * 0.4), s * (0.55 + rng() * 0.2), s * (0.9 + rng() * 0.3));
    m.rotation.set(rng() * 0.4, rng() * 6.28, rng() * 0.4);
    return g;
  },

  // Clump of reeds (works on land and in shallow water)
  reeds(p) {
    const g = place(p);
    const rng = mulberry32(p.seed || 21);
    for (let i = 0; i < 14; i++) {
      const x = (rng() - 0.5) * 0.9, z = (rng() - 0.5) * 0.6, h = 0.45 + rng() * 0.45;
      rod(V(x, WATER_Y, z), V(x + (rng() - 0.5) * 0.14, h, z + (rng() - 0.5) * 0.14), 0.012, MAT.reeds, g, 5);
    }
    return g;
  },

  // Wooden jetty.  size: [width, length]; it runs along local +z from its centre
  jetty(p) {
    const g = place(p);
    const [w, l] = arr(p) || [1.6, 6];
    const m = colorOr('surface', p.color, MAT.wood);
    for (let z = -l / 2 + 0.08; z < l / 2; z += 0.16) mesh(new THREE.BoxGeometry(w, 0.04, 0.14), m, 0, 0.1, z, g);
    // posts end 1 cm under the boards' top: a post top in the same plane as the boards would z-fight (flicker)
    for (let z = -l / 2 + 0.2; z <= l / 2; z += 1.4) for (const sx of [-1, 1]) mesh(new THREE.CylinderGeometry(0.06, 0.06, 0.6, 8), MAT.woodDark, sx * (w / 2 - 0.06), -0.19, z, g);
    if (p.id) ANCHORS[p.id] = { top: g.position.y + 0.12 };
    return g;
  },

  // See-through metal railing or fence: posts and two rails.  size: [length], along local x; height (default 1 m);
  // color: the metal
  railing(p) {
    const g = place(p);
    const L = (p.size && (typeof p.size === 'number' ? p.size : arr(p)[0])) || 2, h = p.height || 1.0;
    const m = colorOr('surface', p.color, MAT.metalDark);
    const n = Math.max(1, Math.round(L / 1.2));
    const geos: THREE.BufferGeometry[] = [];
    for (let i = 0; i <= n; i++) geos.push(at(new THREE.BoxGeometry(0.045, h, 0.045), -L / 2 + L * i / n, h / 2, 0));
    geos.push(at(new THREE.BoxGeometry(L + 0.06, 0.05, 0.06), 0, h - 0.025, 0));   // handrail
    geos.push(at(new THREE.BoxGeometry(L, 0.025, 0.025), 0, h * 0.45, 0));                      // middle rail
    mesh(mergeGeometries(geos), m, 0, 0, 0, g);
    return g;
  },

  // Raised platform people stand on: terrace, viewing deck, boardwalk.  size: [w, h, d]; color: the boards (wood by
  // default); rails: sides with a railing; a deck higher than 0.3 m gets steps on its front (the side `rot` faces).
  deck(p) {
    const g = place(p);
    const [w, h, d] = arr(p) || [3, 0.4, 2];
    const top = colorOr('surface', p.color, MAT.wood);
    const body = Math.max(0.02, h - 0.05);
    mesh(new THREE.BoxGeometry(w - 0.08, body, d - 0.08), MAT.woodDark, 0, body / 2, 0, g);   // the frame under the boards
    const boards: THREE.BufferGeometry[] = [], n = Math.max(2, Math.round(d / 0.2)), bd = d / n;
    for (let i = 0; i < n; i++) boards.push(at(new THREE.BoxGeometry(w, 0.05, bd - 0.025), 0, h - 0.025, -d / 2 + bd * (i + 0.5)));
    mesh(mergeGeometries(boards), top, 0, 0, 0, g);
    if (h > 0.3) {
      const k = Math.ceil(h / 0.2), sw = Math.min(1.2, w * 0.4), steps: THREE.BufferGeometry[] = [];
      for (let i = 1; i < k; i++) steps.push(at(new THREE.BoxGeometry(sw, h * i / k, 0.26), 0, h * i / k / 2, d / 2 + 0.26 * (k - i) - 0.13));
      mesh(mergeGeometries(steps), top, 0, 0, 0, g);
    }
    const sides: Record<string, [number, number, number, number]> = {   // centre x, z, length, yaw
      front: [0, d / 2 - 0.05, w, 0], back: [0, -d / 2 + 0.05, w, 0], left: [-w / 2 + 0.05, 0, d, 90], right: [w / 2 - 0.05, 0, d, 90],
    };
    for (const side of p.rails || []) {
      const s = sides[side]; if (!s) continue;
      const r = PROPS.railing({ at: [0, 0], size: [s[2] - 0.1] }) as THREE.Group;
      root.remove(r); r.position.set(s[0], h, s[1]); r.rotation.y = deg(s[3]); g.add(r);
    }
    if (p.id) ANCHORS[p.id] = { top: g.position.y + h };
    return g;
  },

  // Small rowing boat floating on the water; rot 0 means the bow points along +z, like every other prop
  rowingBoat(p) {
    const outer = place(p);
    if (!p.on) outer.position.y = WATER_Y - 0.06;
    const g = new THREE.Group(); g.rotation.y = -Math.PI / 2; outer.add(g);
    const L = 2.6, W = 0.6;
    const pts = [[-L / 2, -W / 2], [L / 4, -W / 2], [L / 2, 0], [L / 4, W / 2], [-L / 2, W / 2]];
    const sh = new THREE.Shape(pts.map(([x, z]) => new THREE.Vector2(x, z)));
    const hull = new THREE.ExtrudeGeometry(sh, { depth: 0.32, bevelEnabled: true, bevelThickness: 0.03, bevelSize: 0.03, bevelSegments: 2 });
    hull.rotateX(Math.PI / 2); hull.translate(0, 0.32, 0);
    mesh(hull, colorOr('surface', p.color, MAT.boatHull), 0, 0, 0, g);
    const inner = new THREE.ShapeGeometry(sh); inner.rotateX(Math.PI / 2); inner.scale(0.9, 1, 0.82);
    mesh(inner, MAT.wood, 0, 0.36, 0, g);
    for (const x of [-0.6, 0.3]) mesh(new THREE.BoxGeometry(0.18, 0.03, W * 0.9), MAT.woodDark, x, 0.42, 0, g);
    return outer;
  },

  // Street lamp
  streetLamp(p) {
    const g = place(p);
    mesh(new THREE.CylinderGeometry(0.05, 0.07, 3.6, 8), MAT.metalDark, 0, 1.8, 0, g);
    mesh(new RoundedBoxGeometry(0.3, 0.14, 0.3, 1, 0.03), MAT.metalDark, 0, 3.66, 0, g);
    mesh(new THREE.BoxGeometry(0.24, 0.04, 0.24), MAT.bulb, 0, 3.58, 0, g);
    return g;
  },

  // Fire pit: a ring of stones, logs and glowing embers
  firePit(p) {
    const g = place(p);
    for (let i = 0; i < 9; i++) { const a = i / 9 * Math.PI * 2; const s = mesh(new THREE.IcosahedronGeometry(0.1, 0), MAT.rock, Math.cos(a) * 0.4, 0.06, Math.sin(a) * 0.4, g); s.scale.set(1.2, 0.8, 1); }
    mesh(new THREE.CylinderGeometry(0.3, 0.3, 0.03, 16), MAT.ember, 0, 0.02, 0, g);
    for (const a of [0.3, 1.9, 3.6]) { const l = mesh(new THREE.CylinderGeometry(0.04, 0.05, 0.55, 7), MAT.trunk, 0, 0.12, 0, g); l.rotation.set(1.1, a, 0); }
    return g;
  },

  // Dome tent; rot 0 means the door faces +z
  tent(p) {
    const g = place(p);
    const d = mesh(new THREE.SphereGeometry(1, 20, 10, 0, Math.PI * 2, 0, Math.PI / 2), colorOr('fabric', p.color, MAT.tent), 0, 0, 0, g);
    d.scale.set(1.1, 1.0, 1.3);
    const door = mesh(new THREE.CircleGeometry(0.45, 3), MAT.board, 0, 0.32, 1.28, g); door.rotation.z = Math.PI / 2;
    return g;
  },

  // Volleyball net between two poles; rot 0 means the net runs along x
  volleyballNet(p) {
    const g = place(p);
    const w = (p.size && arr(p)[0]) || 9;
    for (const sx of [-1, 1]) mesh(new THREE.CylinderGeometry(0.04, 0.04, 2.5, 8), MAT.metalDark, sx * w / 2, 1.25, 0, g);
    mesh(new THREE.PlaneGeometry(w, 1), MAT.net, 0, 1.93, 0, g);
    mesh(new THREE.BoxGeometry(w, 0.05, 0.02), MAT.signPanel, 0, 2.43, 0, g);
    return g;
  },

  // A ball (beach ball, football).  size: [diameter]
  ball(p) {
    const g = place(p);
    const r = ((p.size && arr(p)[0]) || 0.3) / 2;
    mesh(new THREE.SphereGeometry(r, 20, 14), colorOr('surface', p.color, MAT.ball), 0, r, 0, g);
    return g;
  },

  // String of light bulbs between two poles.  size: [length]
  stringLights(p) {
    const g = place(p);
    const L = (p.size && arr(p)[0]) || 4;
    for (const sx of [-1, 1]) mesh(new THREE.CylinderGeometry(0.03, 0.03, 2.4, 8), MAT.metalDark, sx * L / 2, 1.2, 0, g);
    const n = Math.round(L / 0.35);
    for (let i = 0; i <= n; i++) {
      const x = -L / 2 + L * i / n, sag = 0.35 * (1 - Math.pow(2 * i / n - 1, 2));
      mesh(new THREE.SphereGeometry(0.035, 8, 6), MAT.bulb, x, 2.38 - sag, 0, g);
    }
    return g;
  },
};

// Clothes, skin, hair, a name tag (named people only) and whatever they're holding.
function dressPerson(g: THREE.Object3D, { g: body, hands, headY }: FigureBuild, p: PropParams) {
  const M: Record<Part, THREE.Material> = {
    shirt: paint('figure', p.shirt || 'graphite'), legs: paint('figure', p.legs || 'denim'),
    skin: paint('figure', FIGURE_SKIN), hair: paint('hair', FIGURE_HAIR),
  };
  body.traverse((o) => { const m = o as THREE.Mesh; if (m.isMesh) m.material = M[m.userData.part as Part]; });
  g.add(body);
  if (p.holding === 'snack') {
    const s = mesh(new THREE.CapsuleGeometry(0.036, 0.11, 4, 12), MAT.snack, 0, 0.03, 0.02, hands.R.up);
    s.rotation.set(0, 0.3, Math.PI / 2);
  } else if (p.holding === 'drink') {
    mesh(new THREE.CylinderGeometry(0.03, 0.026, 0.15, 14), MAT.drink, 0, 0.04, 0, hands.R.up);
  }
  if (p.name) addTag(g, p.name, headY + 0.36, p);
  return g;
}

/* ------------------------------------------------------ canvas textures */
// The slide on the screen is redrawn on every colour change, using the slide* material colours.
const slides: { c: HTMLCanvasElement; tex: THREE.CanvasTexture; slide: Slide }[] = [];
function slideTexture(slide: Slide) {
  const c = document.createElement('canvas'); c.width = 1024; c.height = 576;
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 4;
  slides.push({ c, tex, slide });
  return tex;
}
function drawSlides() {
  const css = (m: THREE.MeshStandardMaterial) => '#' + m.color.getHexString();
  for (const { c, tex, slide } of slides) {
    const ctx = c.getContext('2d')!, W = c.width, H = c.height;
    const grad = ctx.createLinearGradient(0, 0, W, H);
    grad.addColorStop(0, css(MAT.slideBg));
    grad.addColorStop(1, css(MAT.slideAccent));
    ctx.fillStyle = grad; ctx.fillRect(0, 0, W, H);
    // a small diorama tile as a logo
    ctx.fillStyle = css(MAT.slideInk);
    ctx.globalAlpha = 0.9;
    ctx.beginPath(); ctx.moveTo(120, 238); ctx.lineTo(190, 204); ctx.lineTo(260, 238); ctx.lineTo(190, 272); ctx.closePath(); ctx.fill();
    ctx.globalAlpha = 0.55;
    ctx.beginPath(); ctx.moveTo(120, 238); ctx.lineTo(190, 272); ctx.lineTo(190, 292); ctx.lineTo(120, 258); ctx.closePath(); ctx.fill();
    ctx.beginPath(); ctx.moveTo(260, 238); ctx.lineTo(190, 272); ctx.lineTo(190, 292); ctx.lineTo(260, 258); ctx.closePath(); ctx.fill();
    ctx.globalAlpha = 1;
    ctx.textBaseline = 'alphabetic';
    ctx.font = '700 150px -apple-system, "Segoe UI", Helvetica, Arial, sans-serif';
    ctx.fillText(slide.title || '', 300, 300);
    ctx.font = '500 68px -apple-system, "Segoe UI", Helvetica, Arial, sans-serif';
    ctx.globalAlpha = 0.85;
    ctx.fillText(slide.subtitle || '', 306, 392);
    ctx.globalAlpha = 1;
    tex.needsUpdate = true;
  }
}
function qrTexture() {
  const N = 25, cell = 8, pad = 2, size = (N + pad * 2) * cell;
  const c = document.createElement('canvas'); c.width = c.height = size;
  const ctx = c.getContext('2d')!;
  ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, size, size);
  ctx.fillStyle = '#2a2a2a';
  const rng = mulberry32(404);
  const finder = (x: number, y: number) => x < 8 && y < 8 || x >= N - 8 && y < 8 || x < 8 && y >= N - 8;
  for (let y = 0; y < N; y++) for (let x = 0; x < N; x++) if (!finder(x, y) && rng() < 0.48) ctx.fillRect((x + pad) * cell, (y + pad) * cell, cell, cell);
  for (const [fx, fy] of [[0, 0], [N - 7, 0], [0, N - 7]]) {
    const X = (fx + pad) * cell, Y = (fy + pad) * cell;
    ctx.fillRect(X, Y, 7 * cell, 7 * cell);
    ctx.fillStyle = '#fff'; ctx.fillRect(X + cell, Y + cell, 5 * cell, 5 * cell);
    ctx.fillStyle = '#2a2a2a'; ctx.fillRect(X + 2 * cell, Y + 2 * cell, 3 * cell, 3 * cell);
  }
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.magFilter = THREE.NearestFilter;
  return tex;
}

/* ------------------------------------------------------- photo markers */
let markers: Marker[] = [];
function photoMarker(x: number, z: number, h: number, y0 = 0, yawOffset = 0) {
  const ring = mesh(new THREE.RingGeometry(0.24, 0.29, 56), MAT.ring, x, y0 + 0.003, z);
  ring.rotation.x = -Math.PI / 2;
  ring.userData.castNone = true;
  const stem = mesh(new THREE.CylinderGeometry(0.004, 0.004, h - 0.18, 6), MAT.stem, x, y0 + (h - 0.18) / 2, z);
  noShadow(stem);
  const f = new THREE.Group();
  f.position.set(x, y0 + h, z);
  mesh(new RoundedBoxGeometry(0.36, 0.28, 0.016, 1, 0.006), MAT.markerRim, 0, 0, 0, f);
  mesh(new THREE.PlaneGeometry(0.29, 0.21), MAT.photo, 0, 0, 0.0085, f);
  noShadow(f);
  root.add(f);
  markers.push({ f, h: y0 + h, phase: rand() * 6.28, yawOffset });
}

/* ------------------------------------------------------- the group's figures */
// layout.people: [{name, shirt, legs, at, pose, rot, prop, holding, arms, doing, based_on}]: one composed scene per
// place from the venue call, each position backed by photos. The model gives rough positions; seats snap to the
// chair, the bench or the table's chair they name.
const SEAT_H: Record<string, number> = { campingChair: 0.42, chair: 0.46, loungeChair: 0.46, barStool: 0.78, bench: 0.46, sofa: 0.42 };
const TABLES = new Set(['bistroTable', 'picnicTable', 'table', 'highTable', 'sideTable']);
const STAND_ON = new Set(['block', 'deck', 'jetty', 'blanket']);
const facingTo = (from: Vec2, to: Vec2) => Math.atan2(to[0] - from[0], to[1] - from[1]) * 180 / Math.PI;
const rotate = ([x, z]: Vec2, rot: number | undefined): Vec2 => { const a = deg(rot); return [x * Math.cos(a) + z * Math.sin(a), -x * Math.sin(a) + z * Math.cos(a)]; };

// Works out each figure's spot. Runs before the props are built, so seats in a seatBlock can be reserved.
function planPeople(layout: SceneLayout) {
  const byId: Record<string, PropSpec> = Object.fromEntries(layout.props.filter((q) => q.id).map((q) => [q.id!, q]));
  const used = new Set<string>();
  const plans: FigurePlan[] = [];
  // a bistro table gets a chair for everyone sitting at it (up to 4)
  const here = (layout.people || []).map((pp) => ({ pp, e: pp }));
  for (const q of layout.props.filter((q) => q.type === 'bistroTable')) {
    const n = here.filter(({ e }) => e.prop === q.id && e.pose !== 'standing').length;
    if (n > (q.chairs ?? 2)) q.chairs = Math.min(n, 4);
  }
  for (const { pp, e } of here) {
    const prop = e.prop !== undefined ? byId[e.prop] : undefined;
    const seated = e.pose !== 'standing';
    const f: FigurePlan = { id: pp.id, name: pp.name, shirt: pp.shirt, legs: pp.legs, hair: 'none',
                holding: e.holding, pose: e.arms, at: [...e.at], rot: e.rot, seated, seatH: 0.46, snapped: false, doing: e.doing };
    if (seated && prop && prop.type === 'seatBlock') {
      // nearest free seat
      const seat = seatBlockSeats(prop);
      let best: { d: number; r: number; c: number; key: string } | null = null;
      for (let r = 0; r < (prop.rows || 1); r++) for (let c = 0; c < (prop.cols || 1); c++) {
        const key = `${prop.id}:${r}:${c}`, s = seat(r, c);
        const d = Math.hypot(s.x - e.at[0], s.z - e.at[1]);
        if (!used.has(key) && (!best || d < best.d)) best = { d, r, c, key };
      }
      if (best) { used.add(best.key); RESERVED.add(best.key); f.seat = [prop.id!, best.r, best.c]; f.snapped = true; }
    } else if (seated && prop && SEAT_H[prop.type] && !used.has(prop.id!)) {
      if (prop.type !== 'bench' && prop.type !== 'sofa') { used.add(prop.id!); f.at = [...prop.at]; }
      f.rot = prop.rot || 0; f.seatH = SEAT_H[prop.type]; f.on = prop.on; f.snapped = true;
    } else if (seated && prop && TABLES.has(prop.type)) {
      // the nearest free chair of the table, facing it
      const offsets: Vec2[] = [];
      if (prop.type === 'bistroTable') {
        const n = prop.chairs ?? 2;
        for (let i = 0; i < n; i++) { const a = (i / n) * Math.PI * 2 + 0.3; offsets.push(rotate([Math.sin(a) * 0.55, Math.cos(a) * 0.55], prop.rot)); }
      } else if (prop.type === 'picnicTable') {
        for (const z of [-0.62, 0.62]) for (const x of [-0.5, 0.5]) offsets.push(rotate([x, z], prop.rot));
      }
      const spots = offsets.map(([x, z], i) => ({ at: [prop.at[0] + x, prop.at[1] + z] as Vec2, key: prop.id + ':' + i })).filter((s) => !used.has(s.key));
      if (spots.length) {
        const s = spots.reduce((a, b) => Math.hypot(a.at[0] - e.at[0], a.at[1] - e.at[1]) <= Math.hypot(b.at[0] - e.at[0], b.at[1] - e.at[1]) ? a : b);
        used.add(s.key); f.at = s.at; f.snapped = true;
      }
      f.rot = facingTo(f.at, prop.at);
      f.seatH = prop.type === 'bistroTable' ? 0.46 : 0.45;
    } else if (seated) {
      f.seatH = 0.1;   // on the ground or a blanket
      if (prop && STAND_ON.has(prop.type)) f.on = prop.id;
    } else if (prop && STAND_ON.has(prop.type)) {
      f.on = prop.id;
    }
    plans.push(f);
  }
  // keep figures that weren't snapped to a seat apart and on the plinth
  const free = plans.filter((f) => !f.snapped && !f.seat);
  for (let it = 0; it < 12; it++) for (const a of free) for (const b of plans) {
    if (a === b || b.seat) continue;
    const dx = a.at[0] - b.at[0], dz = a.at[1] - b.at[1], d = Math.hypot(dx, dz) || 0.01, min = 0.6;
    if (d < min) { const k = (min - d) / d * (b.snapped ? 1 : 0.5); a.at[0] += dx * k; a.at[1] += dz * k; }
  }
  for (const f of free) {
    f.at[0] = THREE.MathUtils.clamp(f.at[0], -PLINTH.hx + 0.3, PLINTH.hx - 0.3);
    f.at[1] = THREE.MathUtils.clamp(f.at[1], -PLINTH.hz + 0.3, PLINTH.hz - 0.3);
  }
  return plans;
}

// Builds the planned figures, after the props (they may sit or stand on them).
function buildPeople(plans: FigurePlan[]) {
  for (const f of plans) {
    const p: PropParams = { id: f.id, name: f.name, shirt: f.shirt, legs: f.legs, hair: f.hair, holding: f.holding, pose: f.pose,
                at: f.at, rot: f.rot, on: f.on && ANCHORS[f.on] ? f.on : undefined };
    try {
      if (f.seat) PROPS.personSeated({ ...p, seat: f.seat });
      else if (f.seated) PROPS.personSeated({ ...p, seatH: f.seatH, pose: f.pose === 'eat' ? 'eat' : (f.seatH < 0.2 ? 'lap' : f.pose) });
      else PROPS.personStanding({ ...p, pose: f.pose || (f.holding ? 'chat' : 'relaxed') });
    } catch (err) { console.warn('Skipped figure', f, err); }
  }
}

/* ------------------------------------------------------------------ build */
const BUILT_ON: Record<string, (p: PropSpec) => number[]> = {
  block: (p) => [((p.size as number[]) || [1, 1, 1])[0], ((p.size as number[]) || [1, 1, 1])[2]],
  jetty: (p) => (p.size as number[]) || [1.6, 6],
  deck: (p) => [((p.size as number[]) || [3, 0.4, 2])[0], ((p.size as number[]) || [3, 0.4, 2])[2]],
};

/**
 * Builds one place. layout: { venue, plinth: { size: [w, d] }, edges, props, people, photos }.
 * opts.markers: build the photo markers from layout.photos (default true; the page animates result.markers).
 * opts.tag: false for no name tags, a function (name, person) => Object3D for the page's own, or unset for an HTML
 *   tag (needs a CSS2DRenderer and a .tag style on the page).
 * opts.table: the shadow catcher and contact shadow under the model (default true).
 * Returns { group, plans, markers, tags, W, D, big, floorAt(x, z), indoor }.
 */
function buildScene(layout: SceneLayout, opts: BuildOptions = {}): BuiltScene {
  OPTS = { markers: true, table: true, ...opts };
  root = new THREE.Group();
  VENUE = layout.venue && typeof layout.venue === 'object' ? layout.venue : { kind: layout.venue || 'venue', indoor: true, ground: 'floor' };
  INDOOR = VENUE.indoor !== false;
  ANCHORS = {}; SEATS = {}; RESERVED = new Set(); markers = []; TAGS = [];
  batches = new Map(); allBatches.push(batches);
  layout = { ...layout, props: layout.props.map((p) => ({ ...p })) };   // planPeople adds chairs to bistro tables
  buildGround(layout);
  for (const p of layout.props) if (p.seat) RESERVED.add(p.seat.join(':'));
  const plans = planPeople(layout);
  for (const p of layout.props) {
    const fn = PROPS[p.type];
    if (!fn) { console.warn('Unknown prop type:', p.type); continue; }
    try { fn(p); } catch (e) { console.warn('Skipped prop', p, e); }
  }
  buildPeople(plans);
  if (OPTS.markers) for (const ph of layout.photos || []) photoMarker(ph.at[0], ph.at[1], ph.h || 2.2, baseY(ph));
  flushBatches();
  root.traverse((o) => {
    if ((o as THREE.Mesh).isMesh) {
      o.castShadow = !o.userData.noShadow && !o.userData.castNone;
      o.receiveShadow = !o.userData.noShadow || o === catcher;
    }
  });
  // the height of the walkable top at a point: the floor, or a stage block or jetty someone could stand on
  const tops = layout.props.filter((p) => BUILT_ON[p.type] && p.id && ANCHORS[p.id]).map((p) => ({ p, size: BUILT_ON[p.type](p), top: ANCHORS[p.id!].top }));
  const floorAt = (x: number, z: number) => {
    let y = FLOOR_TOP;
    for (const { p, size, top } of tops) {
      const [lx, lz] = rotate([x - p.at[0], z - p.at[1]], -(p.rot || 0));
      if (Math.abs(lx) <= size[0] / 2 && Math.abs(lz) <= size[1] / 2) y = Math.max(y, top);
    }
    return y;
  };
  if (currentMode !== 'clay') applyPalette(currentMode);
  const [W, D] = layout.plinth.size;
  return { group: root, plans, markers, tags: TAGS, W, D, big: Math.max(W, D), floorAt, indoor: INDOOR };
}

/**
 * One standing figure on its own (no scene), e.g. for the award ceremony: { shirt, legs } are palette colour names.
 * The figure faces +z. userData.shoulderL / shoulderR (the figure's own left and right, at +x and -x) can be turned
 * to animate the arms: rotation.x lifts the arm forward (negative), rotation.z swings it out to the side.
 */
function makeFigure({ shirt, legs, pose = 'relaxed' }: FigureOptions = {}): THREE.Group {
  const { g: body, hands, headY } = figure({ seated: false, pose, hair: 'none' });
  const M: Record<Part, THREE.Material> = { shirt: paint('figure', shirt || 'graphite'), legs: paint('figure', legs || 'denim'),
              skin: paint('figure', FIGURE_SKIN), hair: paint('hair', FIGURE_HAIR) };
  body.traverse((o) => { const m = o as THREE.Mesh; if (m.isMesh) { m.material = M[m.userData.part as Part]; m.castShadow = true; m.receiveShadow = true; } });
  const g = new THREE.Group(); g.add(body);
  const data: FigureUserData = { shoulderL: hands.L.shoulder, shoulderR: hands.R.shoulder, headY };
  g.userData = data;
  if (currentMode !== 'clay') applyPalette(currentMode);   // new clothes colours
  return g;
}

/** Colour mode for every scene built so far and later: 'natural' (master palette) or 'clay' (no colours). */
function setPaletteMode(mode: string) { applyPalette(mode in PALETTES ? mode as PaletteMode : 'clay'); }

return { buildScene, makeFigure, setPaletteMode, PROPS, MAT, POSES, mulberry32 };
}

/* ======================================================= the default kit */
// One shared kit for code that doesn't need its own.
// A view that builds and disposes scenes (SceneView) makes its own with createSceneKit().
const defaultKit = createSceneKit();
export const { buildScene, makeFigure, setPaletteMode, PROPS, MAT } = defaultKit;
