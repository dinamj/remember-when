// One place of the day: the scene kit's diorama with name tags, its light rig and the photo poles.
import * as THREE from 'three';
import type { SceneKit } from '../../three/sceneKit.ts';
import type { EpisodeModel, PPlace, PPole } from '../episode.ts';
import { lightRig, type LightRig } from './lights.ts';
import { MeshKit, nameTag, pillSprite } from './textures.ts';

export interface PoleView {
  g: THREE.Group;
  frame: THREE.Group;
  fm: THREE.MeshStandardMaterial;
  matA: THREE.MeshBasicMaterial;
  matB: THREE.MeshBasicMaterial;
  num: THREE.Sprite;
  phase: number;
  po: PPole;
  tex: THREE.Texture[] | null;
  /** highlighted (its photo is open) */
  hl?: boolean;
}

export interface PlaceScene {
  scene: THREE.Scene;
  rig: LightRig;
  d: ReturnType<typeof kitScene>;
  poles: PoleView[];
  pl: PPlace;
  home: { pos: THREE.Vector3; target: THREE.Vector3 };
  big: number;
  /** the poles' photos: loading started; resolves when every one has loaded (or failed) */
  texReady?: Promise<void>;
}

/** A place built with the scene kit. */
export function kitScene(kit: SceneKit, M: EpisodeModel, L: PPlace['layout'], opts: { tags?: boolean; table?: boolean; tag?: (name: string, color: string | undefined) => THREE.Object3D } = {}) {
  const s = kit.buildScene(L, { markers: false, table: opts.table ?? true,
    tag: opts.tags === false || !opts.tag ? false : (name, p) => opts.tag!(name, (M.P[p.id ?? ''] || {}).color) });
  return { group: s.group, floorAt: s.floorAt, W: s.W, D: s.D, big: s.big, labels: s.tags };
}

// a pole's frame: width, height, border (m); the photo fills the inside, cropped to its aspect (coverFrame)
const POLE_FRAME = [1.12, 0.86, 0.07] as const;
const POLE_PHOTO_ASPECT = (POLE_FRAME[0] - POLE_FRAME[2]) / (POLE_FRAME[1] - POLE_FRAME[2]);

export function buildPlaceScene(kit: SceneKit, mk: MeshKit, M: EpisodeModel, pl: PPlace): PlaceScene {
  const scene = new THREE.Scene();
  const d = kitScene(kit, M, pl.layout, { tag: (name, color) => nameTag(name, color, 0.32) });
  scene.add(d.group);
  const rig = lightRig(scene, d.big, pl.outdoor);
  // photo poles: ring, pole and a frame that always faces the camera; the frame plays the pole's photos as a small slideshow
  const poles = pl.poles.map((po, i): PoleView => {
    // the pole wears the colour of whoever took most of its photos (violet when unknown)
    const pc = (M.P[po.by] || {}).color || '#7a5ce6', violet = mk.mat(pc), violetBasic = mk.mat(pc, 'basic');
    const [x, z] = po.at, y0 = d.floorAt(x, z);
    const g = new THREE.Group(); g.position.set(x, y0, z); scene.add(g);
    const ring = new THREE.Mesh(new THREE.RingGeometry(0.26, 0.36, 32), violetBasic); ring.rotation.x = -Math.PI / 2; ring.position.y = 0.03; g.add(ring);
    const stick = mk.cyl(0.025, 0.025, 1.95, violet, 0, 0.975, 0, g, 6);
    const frame = new THREE.Group(); frame.position.y = 2.4; g.add(frame);
    const fw = POLE_FRAME[0], fh = POLE_FRAME[1], t = POLE_FRAME[2];
    const fm = new THREE.MeshStandardMaterial({ color: pc, roughness: 0.5, emissive: pc, emissiveIntensity: 0.15 });
    mk.box(fw, t, t, fm, 0, fh / 2, 0, frame); mk.box(fw, t, t, fm, 0, -fh / 2, 0, frame); mk.box(t, fh, t, fm, -fw / 2, 0, 0, frame); mk.box(t, fh, t, fm, fw / 2, 0, 0, frame);
    const back = new THREE.Mesh(new THREE.PlaneGeometry(fw, fh), new THREE.MeshBasicMaterial({ color: pc })); back.rotation.y = Math.PI; back.position.z = -0.01; frame.add(back);
    const matA = new THREE.MeshBasicMaterial({ color: '#efeafd', toneMapped: false });
    const matB = new THREE.MeshBasicMaterial({ color: '#ffffff', toneMapped: false, transparent: true, opacity: 0, depthWrite: false });
    const pa = new THREE.Mesh(new THREE.PlaneGeometry(fw - t, fh - t), matA); frame.add(pa);
    const pb = new THREE.Mesh(new THREE.PlaneGeometry(fw - t, fh - t), matB); pb.position.z = 0.004; frame.add(pb);
    const num = pillSprite(String(i + 1) + (po.photos.length > 1 ? ' · ' + po.photos.length + ' photos' : ''), pc, (M.P[po.by] || {}).ink || '#ffffff', 0.3); num.position.set(0, fh / 2 + 0.24, 0); frame.add(num);
    const hit = new THREE.Mesh(new THREE.SphereGeometry(0.95, 8, 6), new THREE.MeshBasicMaterial({ visible: false })); hit.position.y = -0.3; frame.add(hit);
    [ring, stick, pa, pb, back, ...frame.children].forEach((o) => { o.userData.pole = i; });
    return { g, frame, fm, matA, matB, num, phase: i * 0.37, po, tex: null };
  });
  const home = { pos: new THREE.Vector3(d.W * 0.55, d.big * 0.62, d.D * 0.95), target: new THREE.Vector3(0, 0.6, 0) };
  return { scene, rig, d, poles, pl, home, big: d.big };
}

/** Crops a loaded photo to fill a frame of the given aspect (width / height) without stretching it, like CSS
 *  object-fit: cover: centred across, a bit above centre up and down (faces), as on the map's photo pins. */
export function coverFrame(t: THREE.Texture, aspect: number): void {
  const img = t.image as { naturalWidth?: number; naturalHeight?: number; width: number; height: number } | undefined;
  const iw = img?.naturalWidth || img?.width, ih = img?.naturalHeight || img?.height; if (!iw || !ih) return;
  const a = iw / ih;
  if (a > aspect) { t.repeat.set(aspect / a, 1); t.offset.set((1 - aspect / a) / 2, 0); }
  else { t.repeat.set(1, a / aspect); t.offset.set(0, (1 - a / aspect) * 0.6); }
}

/** Loads the poles' photos (small copies, see episode.ts) once; resolves when all have loaded or failed. A photo
 *  shows on its pole once it has loaded. The engine calls it ahead of time (PlayerEngine.preparePlace). */
export function ensurePoleTextures(S: PlaceScene, loader: THREE.TextureLoader): Promise<void> {
  if (S.texReady) return S.texReady;
  const loads: Promise<void>[] = [];
  S.poles.forEach((p) => {
    p.tex = p.po.photos.map((ph, k) => {
      let done = () => {};
      loads.push(new Promise<void>((res) => { done = res; }));
      const t = loader.load(ph.thumb || ph.url, () => {
        coverFrame(t, POLE_PHOTO_ASPECT);
        if (k === 0) { p.matA.map = t; p.matA.color.set('#ffffff'); p.matA.needsUpdate = true; }
        if (k === 1) { p.matB.map = t; p.matB.needsUpdate = true; }
        done();
      }, undefined, () => done());
      t.colorSpace = THREE.SRGBColorSpace; return t;
    });
  });
  S.texReady = Promise.all(loads).then(() => {});
  return S.texReady;
}
