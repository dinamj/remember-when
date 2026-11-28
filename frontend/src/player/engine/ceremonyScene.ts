// The award ceremony's 3D stage: a round stage with bulbs, curtains, a lit arch and a banner; the group as the kit's
// mannequins in their own clothes; a podium that rises behind them; the flying star; confetti; the spotlight and the
// camera. Inspired by the bonus-star ceremonies at the end of party board games, in our own look.
// ceremonyFrame). The beats (what happens when) are in ../controller.ts; it calls the methods below.
import * as THREE from 'three';
import type { SceneKit } from '../../three/sceneKit.ts';
import type { EpisodeModel } from '../episode.ts';
import { ease, lerp, reduceMotion } from '../util.ts';
import { RULES } from '../rules.ts';
import { MeshKit, pillSprite, textTex } from './textures.ts';

// the group stands in a line at CER_LINE_Z; the podium rises behind them at CER_PODIUM_Z, so it never comes up through
// anyone (before, it rose where they stood)
export const CER_LINE_Z = 0.6, CER_PODIUM_Z = -1.4;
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
  /** the podium's steps: place → [x, height, colour] */
  readonly steps: Record<number, [number, number, string]> = { 1: [0, 1.25, '#f2c94c'], 2: [-1.75, 0.85, '#d9dbe4'], 3: [1.75, 0.55, '#e0a46a'] };

  private readonly M: EpisodeModel;
  private readonly spot: THREE.SpotLight;
  private readonly star: THREE.Mesh;
  private readonly podium: THREE.Group;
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
  private podiumT = 0;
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
    // podium, hidden until the final ranking
    const podium = new THREE.Group(); podium.visible = false; scene.add(podium);
    Object.entries(this.steps).forEach(([n, [x, h, c]]) => {
      const tex = textTex(n, c, '#23252a', 1.6 / h);
      const side = new THREE.MeshStandardMaterial({ color: c, roughness: 0.6 }), front = new THREE.MeshStandardMaterial({ map: tex, roughness: 0.6 });
      const b = new THREE.Mesh(new THREE.BoxGeometry(1.6, h, 1.3), [side, side, side, side, front, side]); b.position.set(x, STAGE_Y + h / 2, CER_PODIUM_Z); b.castShadow = b.receiveShadow = true; podium.add(b);
    });
    this.podium = podium;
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

  private setTally(id: string) {
    const f = this.figs[id]; if (!f) return;
    if (f.tally) { f.g.remove(f.tally); f.tally.material.map?.dispose(); f.tally.material.dispose(); }
    const t = pillSprite('★ ' + (this.stars[id] || 0), '#f2c94c', '#23252a', 0.24); t.position.set(0, 2.36, 0); f.g.add(t); f.tally = t;
  }

  /** Everyone back in line with no stars, the podium down, the camera at the start (resetCeremony). */
  reset(camera: THREE.PerspectiveCamera): void {
    this.stars = {}; this.cheer = {}; this.moves = []; this.sweep = false; this.spotGoal = 0; this.podium.visible = false; this.star.visible = false; this.starFly = null; this.confT = -1; this.podiumT = 0;
    this.cs.forEach((c) => c.p.set(0, -50, 0));
    this.M.people.forEach(({ id }, i) => { const f = this.figs[id]; f.g.position.set(this.lineX(i), STAGE_Y, CER_LINE_Z); f.y0 = STAGE_Y; f.g.rotation.set(0, 0, 0); this.setTally(id); });
    this.camGoal.set(0, 2.7, 9.6); this.lookGoal.set(0, 1.3, 0);
    camera.position.set(0, 4.2, 14); this.look.set(0, 1.3, 0);
  }

  /** Before an award: the wide shot, drumroll light sweeping over the line. */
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
    this.starFly = { t0: performance.now(), from: new THREE.Vector3(f.g.position.x, 8, 0.6), to: new THREE.Vector3(f.g.position.x, f.y0 + 2.9, 0.6) };
  }

  /** The star counts: the tally goes up, the winner cheers, confetti. */
  award(id: string): void {
    this.stars[id] = (this.stars[id] || 0) + 1; this.setTally(id);
    this.cheer[id] = performance.now() + 2600; this.confetti(this.figX(id));
  }

  /** The final ranking: the wide shot, the podium starts to rise. */
  podiumUp(): void {
    this.camGoal.set(0, 3.0, 10.2); this.lookGoal.set(0, 1.6, 0);
    this.podium.visible = true; this.podium.position.y = -2.2; this.podiumT = performance.now();
  }

  /** A person takes their place: onto a step (1 to 3), or beside the podium (4 and below). */
  toPlace(id: string, place: number): void {
    const f = this.figs[id]; if (!f) return;
    const st = this.steps[place];
    const to = place > 3 ? new THREE.Vector3(-3.9 - (place - 4) * 0.9, STAGE_Y, CER_LINE_Z + 1.2) : new THREE.Vector3(st[0], STAGE_Y + st[1], CER_PODIUM_Z);
    this.moves.push({ f, from: f.g.position.clone(), to, t0: performance.now(), dur: RULES.cerJumpMs }); f.y0 = to.y;
    this.spotGoal = to.x;
    if (place === 1) { this.confetti(0); this.cheer[id] = performance.now() + 60000; }
  }

  private confetti(x: number) {
    this.confT = performance.now();
    this.cs.forEach((c) => { c.p.set(x + (Math.random() - 0.5) * 3, 6 + Math.random() * 3, 0.6 + (Math.random() - 0.5) * 3); c.v.set((Math.random() - 0.5) * 1.2, -0.6 - Math.random() * 1.2, (Math.random() - 0.5) * 0.8); });
  }

  /** One frame: spotlight, bulbs, figures, podium, star, confetti and the camera (ceremonyFrame). */
  frame(now: number, dt: number, camera: THREE.PerspectiveCamera, fitK: (base: number) => number): void {
    const still = reduceMotion();
    // spotlight
    this.spotX = this.sweep ? Math.sin(now / 240) * 2.9 : lerp(this.spotX, this.spotGoal, 0.12);
    this.spotZ = lerp(this.spotZ, this.podium.visible ? CER_PODIUM_Z : CER_LINE_Z, 0.08);
    this.spot.target.position.set(this.spotX, 0.5, this.spotZ); this.spot.position.set(this.spotX * 0.3, 10, 4.5);
    this.bulbs.forEach((b, i) => { b.material.emissiveIntensity = 0.6 + 0.9 * (0.5 + 0.5 * Math.sin(now / 160 + i * 0.9)); });
    // figures: idle, cheering winner, clapping others, moving to the podium
    const anyCheer = Object.values(this.cheer).some((t) => now < t);
    Object.entries(this.figs).forEach(([id, f], i) => {
      const cheering = this.cheer[id] && now < this.cheer[id];
      let y = f.y0;
      if (cheering && !still) { y += Math.abs(Math.sin(now / 170)) * 0.45; f.armL.rotation.z = -2.7; f.armR.rotation.z = 2.7; f.g.rotation.y = Math.sin(now / 300) * 0.3; }
      else if (anyCheer && !still) { f.armL.rotation.z = -0.5 - 0.35 * Math.abs(Math.sin(now / 90 + i)); f.armR.rotation.z = 0.5 + 0.35 * Math.abs(Math.sin(now / 90 + i)); f.armL.rotation.x = f.armR.rotation.x = -0.9; f.g.rotation.y = 0; }
      else { f.armL.rotation.z = -0.12; f.armR.rotation.z = 0.12; f.armL.rotation.x = f.armR.rotation.x = 0; f.g.rotation.y = Math.sin(now / 900 + i) * 0.08; y += Math.sin(now / 500 + i) * 0.01; }
      const mv = this.moves.find((m) => m.f === f);
      if (mv) {
        // onto a step, the height leads so the figure is up before it crosses the step's edge; on the floor (4th place
        // and below), stepping forward out of the line leads, so nobody walks through the others. Plus a hop.
        const k = Math.min(1, (now - mv.t0) / mv.dur), e = ease(k), up = ease(Math.min(1, k * 1.8));
        const climb = mv.to.y > mv.from.y + 0.05;
        f.g.position.x = lerp(mv.from.x, mv.to.x, e); f.g.position.z = lerp(mv.from.z, mv.to.z, climb ? e : up);
        f.g.position.y = lerp(mv.from.y, mv.to.y, up) + Math.sin(Math.PI * k) * 0.35;
        if (k >= 1) { f.g.position.copy(mv.to); this.moves.splice(this.moves.indexOf(mv), 1); }
      } else f.g.position.y = y;
    });
    // podium rising: eased with a slight overshoot
    if (this.podium.visible && this.podiumT) {
      const k = Math.min(1, (now - this.podiumT) / RULES.cerPodiumRiseMs), c = 1.4;
      this.podium.position.y = -2.2 * (1 - (1 + (c + 1) * Math.pow(k - 1, 3) + c * Math.pow(k - 1, 2)));
      if (k >= 1) { this.podium.position.y = 0; this.podiumT = 0; }
    }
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
