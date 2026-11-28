// The award ceremony's 3D stage: a round stage with bulbs, curtains, a lit arch and a banner; the group as the kit's
// mannequins in their own clothes; the pedestal of the star of the day; the flying star; confetti; the spotlight and
// the camera. Inspired by the bonus-star ceremonies at the end of party board games, in our own look. No podium with
// places: almost everyone gets a star, and only the star of the day is celebrated.
// ceremonyFrame). The beats (what happens when) are in ../controller.ts; it calls the methods below.
import * as THREE from 'three';
import type { SceneKit } from '../../three/sceneKit.ts';
import type { EpisodeModel } from '../episode.ts';
import { ease, lerp, reduceMotion } from '../util.ts';
import { RULES } from '../rules.ts';
import { canvasTex, MeshKit, pillSprite, textTex } from './textures.ts';

// the group stands in a line at CER_LINE_Z. The star of the day steps out in front of it, to the middle at CER_STAR_Z,
// and the pedestal rises under them there: nobody stands in its way, and nobody has to jump over the others.
export const CER_LINE_Z = 0.6, CER_STAR_Z = 2.5;
const PEDESTAL: [number, number, number] = [1.05, 0.55, 0.95];   // width, height, depth: a block about knee to hip high
const HOP = 0.38;   // the star of the day's jump on the pedestal
/** when the star of the day steps out, the others stand at least this far to each side of the middle, this far apart:
 *  seen from the camera, the star and the pedestal in front cover about ±0.8 of the line */
const GAP_X = 1.45, SIDE_STEP_X = 1.6;
const STAR_FWD = 0.1;   // they stand a little in front of the pedestal's centre, so their feet read as on the middle of its top
const STAGE_Y = 0.54;
const BG = '#26223f';

interface Fig {
  g: THREE.Group;
  /** the arms on the viewer's left and right (the figure faces the camera) */
  armL: THREE.Object3D;
  armR: THREE.Object3D;
  /** the height it stands at (the stage, or its step) */
  y0: number;
  tally: THREE.Sprite | null;
}
interface Move { f: Fig; from: THREE.Vector3; to: THREE.Vector3; t0: number; dur: number }
interface Confetto { p: THREE.Vector3; v: THREE.Vector3; r: THREE.Euler; s: THREE.Vector3 }

function starGeometry(ro: number, ri: number, depth: number): THREE.ExtrudeGeometry {
  const sh = new THREE.Shape();
  for (let i = 0; i < 10; i++) { const a = Math.PI / 2 + i * Math.PI / 5, r = i % 2 ? ri : ro; if (i) sh.lineTo(Math.cos(a) * r, Math.sin(a) * r); else sh.moveTo(Math.cos(a) * r, Math.sin(a) * r); }
  const g = new THREE.ExtrudeGeometry(sh, { depth, bevelEnabled: true, bevelThickness: depth * 0.4, bevelSize: ro * 0.08, bevelSegments: 2 }); g.center(); return g;
}

export class CeremonyScene {
  static readonly background = BG;
  readonly scene: THREE.Scene;
  /** stars each person got so far */
  stars: Record<string, number> = {};

  private readonly M: EpisodeModel;
  private readonly spot: THREE.SpotLight;
  private readonly star: THREE.Mesh;
  private readonly pedestal: THREE.Mesh;
  /** the star of the day's contact shadow on the pedestal's top face */
  private readonly blob: THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
  private readonly conf: THREE.InstancedMesh;
  private readonly cs: Confetto[] = [];
  private readonly bulbs: THREE.Mesh<THREE.BufferGeometry, THREE.MeshStandardMaterial>[] = [];
  private readonly figs: Record<string, Fig> = {};
  private cheer: Record<string, number> = {};
  private moves: Move[] = [];
  private sweep = false;
  private spotX = 0;
  private spotGoal = 0;
  private spotZ = CER_LINE_Z;
  private starFly: { t0: number; from: THREE.Vector3; to: THREE.Vector3 } | null = null;
  private confT = -1;
  private pedestalT = 0;
  /** the star of the day, once they step out of the line */
  private starId: string | null = null;
  private readonly camGoal = new THREE.Vector3(0, 2.7, 9.6);
  private readonly lookGoal = new THREE.Vector3(0, 1.3, 0);
  private readonly look = new THREE.Vector3(0, 1.3, 0);
  private readonly cerGoal = new THREE.Vector3();
  private readonly cerLook = new THREE.Vector3();
  private readonly m4 = new THREE.Matrix4();
  private readonly q = new THREE.Quaternion();
  private readonly one = new THREE.Vector3(1, 1, 1);

  constructor(kit: SceneKit, mk: MeshKit, M: EpisodeModel) {
    this.M = M;
    const scene = new THREE.Scene(); scene.background = new THREE.Color(BG); scene.fog = new THREE.Fog(BG, 16, 38);
    this.scene = scene;
    scene.add(new THREE.HemisphereLight('#c9c0ff', '#2a2540', 1.1));
    const key = new THREE.DirectionalLight('#fff1dc', 0.9); key.position.set(4, 9, 8); scene.add(key);
    const spot = new THREE.SpotLight('#fff3d6', 120, 30, 0.3, 0.45, 1.3); spot.position.set(0, 10, 4); spot.castShadow = true; spot.shadow.mapSize.set(1024, 1024); scene.add(spot); scene.add(spot.target);
    this.spot = spot;
    const floor = new THREE.Mesh(new THREE.CircleGeometry(30, 48), new THREE.MeshStandardMaterial({ color: '#2f2a4d', roughness: 0.9 })); floor.rotation.x = -Math.PI / 2; floor.receiveShadow = true; scene.add(floor);
    // round stage with a ring of bulbs
    mk.cyl(5.6, 5.9, 0.5, mk.mat('#5b45b0'), 0, 0.25, 0, scene, 40).receiveShadow = true;
    const top = mk.cyl(5.3, 5.3, 0.04, new THREE.MeshStandardMaterial({ color: '#efeafd', roughness: 0.6 }), 0, 0.52, 0, scene, 40); top.receiveShadow = true;
    const bulb = new THREE.MeshStandardMaterial({ color: '#ffe6a8', emissive: '#ffd47a', emissiveIntensity: 1.4 });
    const addBulb = (r: number, x: number, y: number, z: number) => { this.bulbs.push(mk.add(new THREE.SphereGeometry(r, 8, 6), bulb.clone(), x, y, z, scene) as THREE.Mesh<THREE.BufferGeometry, THREE.MeshStandardMaterial>); };
    for (let i = 0; i < 36; i++) { const a = i / 36 * Math.PI * 2; addBulb(0.08, Math.cos(a) * 5.75, 0.52, Math.sin(a) * 5.75); }
    // backdrop: curtain folds, a lit arch and stars
    for (let i = -9; i <= 9; i++) mk.box(1.05, 9, 0.5, mk.mat(i % 2 ? '#43306f' : '#4f3a82'), i * 1.0, 4.5, -5.2 + Math.abs(i) * 0.05 + (i % 2 ? 0.12 : 0), scene);
    const arch = new THREE.Mesh(new THREE.TorusGeometry(5.2, 0.16, 8, 48, Math.PI), new THREE.MeshStandardMaterial({ color: '#7a5ce6', emissive: '#7a5ce6', emissiveIntensity: 0.9 })); arch.position.set(0, 0.5, -4.4); scene.add(arch);
    for (let i = 0; i <= 18; i++) { const a = i / 18 * Math.PI; addBulb(0.1, Math.cos(a) * 5.2, 0.5 + Math.sin(a) * 5.2, -4.25); }
    bulb.dispose();
    const banner = new THREE.Mesh(new THREE.PlaneGeometry(6.4, 1.1), new THREE.MeshBasicMaterial({ map: textTex((M.dayName || 'Our day').toUpperCase() + ' · AWARDS', BG, '#f2c94c', 6.4 / 1.1) }));
    banner.position.set(0, 7.1, -4.6); scene.add(banner);
    const gold = new THREE.MeshStandardMaterial({ color: '#f2c94c', emissive: '#b97d00', emissiveIntensity: 0.5, metalness: 0.4, roughness: 0.35 });
    ([[-6.6, 6.2, 0.55], [6.6, 6.0, 0.5], [-7.4, 2.6, 0.38], [7.3, 2.9, 0.42]] as const).forEach(([x, y, r]) => { const m = new THREE.Mesh(starGeometry(r, r * 0.45, 0.12), gold); m.position.set(x, y, -4.7); scene.add(m); });
    // the group on stage: the kit's mannequins in each person's clothes
    M.people.forEach((p, i) => {
      const g = kit.makeFigure({ shirt: p.shirtName, legs: p.legsName });
      const ud = g.userData as { shoulderL: THREE.Group; shoulderR: THREE.Group };
      g.position.set(this.lineX(i), STAGE_Y, CER_LINE_Z); scene.add(g);
      const tag = pillSprite(p.name.toUpperCase(), 'rgba(255,255,255,0.96)', '#23252a', 0.26); tag.position.set(0, 2.0, 0); g.add(tag);
      this.figs[p.id] = { g, armL: ud.shoulderR, armR: ud.shoulderL, y0: STAGE_Y, tally: null };
    });
    // the star of the day's pedestal, under the stage until the end
    const [pw, ph, pd] = PEDESTAL;
    const side = new THREE.MeshStandardMaterial({ color: '#f2c94c', emissive: '#b97d00', emissiveIntensity: 0.25, roughness: 0.5 });
    const front = new THREE.MeshStandardMaterial({ map: textTex('★', '#f2c94c', '#23252a', pw / ph), roughness: 0.5 });
    const pedestal = new THREE.Mesh(new THREE.BoxGeometry(pw, ph, pd), [side, side, side, side, front, side]);
    pedestal.position.set(0, STAGE_Y - ph, CER_STAR_Z); pedestal.castShadow = pedestal.receiveShadow = true; pedestal.visible = false; scene.add(pedestal);
    this.pedestal = pedestal;
    const blobTex = canvasTex(128, 128, (g, w, h) => { const r = g.createRadialGradient(w / 2, h / 2, 0, w / 2, h / 2, w / 2); r.addColorStop(0, 'rgba(40,30,10,0.75)'); r.addColorStop(1, 'rgba(40,30,10,0)'); g.fillStyle = r; g.fillRect(0, 0, w, h); });
    const blob = new THREE.Mesh(new THREE.PlaneGeometry(0.8, 0.55), new THREE.MeshBasicMaterial({ map: blobTex, transparent: true, depthWrite: false }));
    blob.rotation.x = -Math.PI / 2; blob.position.set(0, ph / 2 + 0.004, STAR_FWD); pedestal.add(blob);
    this.blob = blob;
    // the flying star and confetti
    const star = new THREE.Mesh(starGeometry(0.42, 0.19, 0.14), gold); star.visible = false; scene.add(star);
    this.star = star;
    const N = 320, conf = new THREE.InstancedMesh(new THREE.PlaneGeometry(0.07, 0.13), new THREE.MeshBasicMaterial({ color: '#ffffff', side: THREE.DoubleSide }), N);
    const cc = new THREE.Color(), cols = ['#f2c94c', '#7a5ce6', '#e9bd45', '#4469c4', '#d9606a', '#4f9e62', '#ffffff'];
    for (let i = 0; i < N; i++) { conf.setColorAt(i, cc.set(cols[i % cols.length])); this.cs.push({ p: new THREE.Vector3(0, -50, 0), v: new THREE.Vector3(), r: new THREE.Euler(), s: new THREE.Vector3(Math.random() * 4, Math.random() * 4, Math.random() * 4) }); }
    // park everything below the floor until the first confetti
    this.cs.forEach((c, i) => { this.m4.compose(c.p, this.q.setFromEuler(c.r), this.one); conf.setMatrixAt(i, this.m4); });
    conf.frustumCulled = false; scene.add(conf);
    this.conf = conf;
  }

  private lineX(i: number) { return (i - (this.M.people.length - 1) / 2) * 1.7; }

  /** x of a person's figure */
  figX(id: string): number { return this.figs[id]?.g.position.x ?? 0; }

  private setTally(id: string, crown = false) {
    const f = this.figs[id]; if (!f) return;
    if (f.tally) { f.g.remove(f.tally); f.tally.material.map?.dispose(); f.tally.material.dispose(); }
    const t = pillSprite('★ ' + (this.stars[id] || 0) + (crown ? '  STAR OF THE DAY' : ''), '#f2c94c', '#23252a', 0.24); t.position.set(0, 2.36, 0); f.g.add(t); f.tally = t;
  }

  /** Everyone back in line with no stars, the pedestal down, the camera at the start (resetCeremony). */
  reset(camera: THREE.PerspectiveCamera): void {
    this.stars = {}; this.cheer = {}; this.moves = []; this.sweep = false; this.spotGoal = 0; this.star.visible = false; this.starFly = null; this.confT = -1;
    this.pedestal.visible = false; this.pedestal.position.y = STAGE_Y - PEDESTAL[1]; this.pedestalT = 0; this.starId = null;
    this.cs.forEach((c) => c.p.set(0, -50, 0));
    this.M.people.forEach(({ id }, i) => { const f = this.figs[id]; f.g.position.set(this.lineX(i), STAGE_Y, CER_LINE_Z); f.y0 = STAGE_Y; f.g.rotation.set(0, 0, 0); this.setTally(id); });
    this.camGoal.set(0, 2.7, 9.6); this.lookGoal.set(0, 1.3, 0);
    camera.position.set(0, 4.2, 14); this.look.set(0, 1.3, 0);
  }

  /** Before an award: the wide shot, the light sweeping over the line. */
  tease(): void { this.camGoal.set(0, 2.7, 9.6); this.lookGoal.set(0, 1.3, 0); this.sweep = true; }

  /** The spotlight and the camera turn to the winner. */
  reveal(id: string): void {
    const x = this.figX(id);
    this.sweep = false; this.spotGoal = x; this.camGoal.set(x * 0.55, 2.3, 7.4); this.lookGoal.set(x * 0.8, 1.4, 0.4);
  }

  /** The star flies in and lands above the winner. */
  flyStar(id: string): void {
    const f = this.figs[id]; if (!f) return;
    this.star.visible = true;
    this.starFly = { t0: this.clock, from: new THREE.Vector3(f.g.position.x, 8, 0.6), to: new THREE.Vector3(f.g.position.x, f.y0 + 2.9, 0.6) };
  }

  /** The star counts: the tally goes up, the winner cheers, confetti. quiet: only the tally (an award skipped over
   *  with Next / Previous). */
  award(id: string, quiet = false): void {
    this.stars[id] = (this.stars[id] || 0) + 1; this.setTally(id);
    if (quiet) return;
    this.cheer[id] = this.clock + 2600; this.confetti(this.figX(id));
  }

  /** The star of the day steps out of the line to the front of the stage, in the middle; the others clap. */
  stepOut(id: string): void {
    const f = this.figs[id]; if (!f) return;
    this.starId = id; this.sweep = false; this.spotGoal = 0;
    const t0 = this.clock;
    this.moves.push({ f, from: f.g.position.clone(), to: new THREE.Vector3(0, STAGE_Y, CER_STAR_Z + STAR_FWD), t0, dur: RULES.cerJumpMs });
    // the others make room: they step apart to both sides, so nobody stands behind the pedestal and the star of the day
    //. More of them go left, where the award card doesn't cover the stage.
    const rest = this.M.people.map((p) => p.id).filter((k) => k !== id && this.figs[k]), left = Math.ceil(rest.length / 2);
    rest.forEach((k, i) => {
      const x = i < left ? -(GAP_X + (left - 1 - i) * SIDE_STEP_X) : GAP_X + (i - left) * SIDE_STEP_X, g = this.figs[k].g;
      this.moves.push({ f: this.figs[k], from: g.position.clone(), to: new THREE.Vector3(x, STAGE_Y, CER_LINE_Z), t0, dur: RULES.cerJumpMs });
    });
    this.cheer[`clap:${id}`] = this.clock + RULES.cerJumpMs;   // not a figure's id: only makes the others clap meanwhile
    this.camGoal.set(0, 2.9, 10.4); this.lookGoal.set(0, 1.5, 1.2);
  }

  /** The pedestal rises under the star of the day and lifts them up: they jump and cheer, confetti, the tally says so. */
  crown(id: string): void {
    const f = this.figs[id]; if (!f) return;
    this.pedestal.visible = true; this.pedestalT = this.clock;
    f.y0 = STAGE_Y + PEDESTAL[1];
    this.cheer[id] = this.clock + 60000; this.confetti(0); this.setTally(id, true);
    this.camGoal.set(0, 2.6, 10.4); this.lookGoal.set(0, 1.75, 1.6);
  }

  private confetti(x: number) {
    this.confT = this.clock;
    this.cs.forEach((c) => { c.p.set(x + (Math.random() - 0.5) * 3, 6 + Math.random() * 3, 0.6 + (Math.random() - 0.5) * 3); c.v.set((Math.random() - 0.5) * 1.2, -0.6 - Math.random() * 1.2, (Math.random() - 0.5) * 0.8); });
  }

  /** The stage's own clock (ms), set by each frame: it stops while the ceremony is paused (PlayerEngine.holdCeremony),
   *  so the confetti, the cheering, the star and the camera hold where they are. */
  private clock = 0;

  /** One frame: spotlight, bulbs, figures, pedestal, star, confetti and the camera (ceremonyFrame). */
  frame(now: number, dt: number, camera: THREE.PerspectiveCamera, fitK: (base: number) => number): void {
    this.clock = now;
    const still = reduceMotion();
    // spotlight
    this.spotX = this.sweep ? Math.sin(now / 240) * 2.9 : lerp(this.spotX, this.spotGoal, 0.12);
    this.spotZ = lerp(this.spotZ, this.starId ? CER_STAR_Z : CER_LINE_Z, 0.08);
    this.spot.target.position.set(this.spotX, 0.5, this.spotZ); this.spot.position.set(this.spotX * 0.3, 10, 4.5);
    this.bulbs.forEach((b, i) => { b.material.emissiveIntensity = 0.6 + 0.9 * (0.5 + 0.5 * Math.sin(now / 160 + i * 0.9)); });
    // the pedestal rising out of the stage: eased with a slight overshoot (before the figures: the star rides on it)
    if (this.pedestal.visible) {
      const k = Math.min(1, (now - this.pedestalT) / RULES.cerPedestalRiseMs), c = 1.4;
      const up = still ? 1 : 1 + (c + 1) * Math.pow(k - 1, 3) + c * Math.pow(k - 1, 2);
      this.pedestal.position.y = STAGE_Y - PEDESTAL[1] / 2 + PEDESTAL[1] * up;
    }
    // figures: idle, cheering winner, clapping others, the star of the day stepping out and standing on the pedestal
    const anyCheer = Object.values(this.cheer).some((t) => now < t);
    const pedTop = this.pedestal.position.y + PEDESTAL[1] / 2;
    Object.entries(this.figs).forEach(([id, f], i) => {
      const cheering = this.cheer[id] && now < this.cheer[id];
      let y = id === this.starId && this.pedestalT ? Math.max(STAGE_Y, pedTop) : f.y0;
      // the star of the day jumps and lands back on the pedestal, resting between jumps; the others' quick hops as before
      const hop = id === this.starId ? Math.max(0, Math.sin(now / 160)) * HOP : Math.abs(Math.sin(now / 170)) * 0.45;
      if (id === this.starId) { const s = 1 - 0.45 * (cheering && !still ? hop / HOP : 0); this.blob.scale.set(s, s, 1); this.blob.material.opacity = s; }
      if (cheering && !still) { y += hop; f.armL.rotation.z = -2.7; f.armR.rotation.z = 2.7; f.g.rotation.y = Math.sin(now / 300) * 0.3; }
      else if (anyCheer && !still) { f.armL.rotation.z = -0.5 - 0.35 * Math.abs(Math.sin(now / 90 + i)); f.armR.rotation.z = 0.5 + 0.35 * Math.abs(Math.sin(now / 90 + i)); f.armL.rotation.x = f.armR.rotation.x = -0.9; f.g.rotation.y = 0; }
      else { f.armL.rotation.z = -0.12; f.armR.rotation.z = 0.12; f.armL.rotation.x = f.armR.rotation.x = 0; f.g.rotation.y = Math.sin(now / 900 + i) * 0.08; y += Math.sin(now / 500 + i) * 0.01; }
      const mv = this.moves.find((m) => m.f === f);
      if (mv) {
        // stepping forward out of the line leads, then across to the middle, so nobody walks through the others. Plus a hop.
        const k = Math.min(1, (now - mv.t0) / mv.dur), e = ease(k), fwd = ease(Math.min(1, k * 1.8));
        f.g.position.x = lerp(mv.from.x, mv.to.x, e); f.g.position.z = lerp(mv.from.z, mv.to.z, fwd);
        f.g.position.y = lerp(mv.from.y, mv.to.y, fwd) + Math.sin(Math.PI * k) * 0.35;
        if (k >= 1) { f.g.position.copy(mv.to); this.moves.splice(this.moves.indexOf(mv), 1); }
      } else f.g.position.y = y;
    });
    // the star flies in and lands above the winner, then shrinks into the tally
    if (this.starFly) {
      const s = this.starFly, k = (now - s.t0) / 1100, st = this.star;
      if (k < 1) { st.position.lerpVectors(s.from, s.to, ease(k)); st.position.y += Math.sin(Math.PI * k) * 1.2; st.rotation.y = k * 14; st.scale.setScalar(1.2); }
      else if (k < 1.6) { st.position.copy(s.to); st.rotation.y += dt * 6; st.scale.setScalar(1.2 * (1 - (k - 1) / 0.6)); }
      else { st.visible = false; this.starFly = null; }
    }
    // confetti
    if (this.confT > 0) {
      this.cs.forEach((c, i) => {
        c.p.addScaledVector(c.v, dt); c.v.x += Math.sin(now / 400 + i) * dt * 0.3; c.r.x += c.s.x * dt; c.r.y += c.s.y * dt; c.r.z += c.s.z * dt;
        this.m4.compose(c.p, this.q.setFromEuler(c.r), this.one); this.conf.setMatrixAt(i, this.m4);
      });
      this.conf.instanceMatrix.needsUpdate = true;
      if (now - this.confT > 9000) this.confT = -1;
    }
    // camera; tall screens: step back further and aim lower, so the stage sits above the award card
    const portrait = camera.aspect < 1;
    this.cerLook.copy(this.lookGoal); if (portrait) this.cerLook.y -= 2.2;
    this.cerGoal.copy(this.camGoal).sub(this.lookGoal).multiplyScalar(fitK(portrait ? 1.6 : 1.3)).add(this.cerLook);
    camera.position.lerp(this.cerGoal, 0.04); this.look.lerp(this.cerLook, 0.06);
    camera.position.x += Math.sin(now / 2400) * 0.004; camera.lookAt(this.look);
  }
}
