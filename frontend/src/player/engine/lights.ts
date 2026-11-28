// Light rig of the map and the places, and the time of day on it (sun position and colour, sky).
import * as THREE from 'three';
import { lerp, skyColor, sunAt } from '../util.ts';

export interface LightRig {
  hemi: THREE.HemisphereLight;
  sun: THREE.DirectionalLight;
  big: number;
  outdoor: boolean;
  /** the sun's offset from what the camera looks at (set by applyLight) */
  off?: THREE.Vector3;
}

export function lightRig(scene: THREE.Scene, big: number, outdoor: boolean): LightRig {
  const hemi = new THREE.HemisphereLight('#ffffff', '#b8ad9a', 1.6); scene.add(hemi);
  const sun = new THREE.DirectionalLight('#fff6e8', 2.6); sun.castShadow = true; sun.shadow.mapSize.set(2048, 2048); sun.shadow.bias = -0.0006; sun.shadow.radius = 4;
  const sc = sun.shadow.camera; sc.left = sc.bottom = -big * 0.85; sc.right = sc.top = big * 0.85; sc.near = 1; sc.far = big * 5;
  scene.add(sun); scene.add(sun.target);
  return { hemi, sun, big, outdoor };
}

/** Sets the rig and the scene's background for the time t (minutes). indoor: a place without the open sky.
 *  Returns the background colour. */
export function applyLight(scene: THREE.Scene, rig: LightRig, indoor: boolean, t: number): THREE.Color {
  const s = sunAt(t), big = rig.big;
  const az = lerp(-0.9, 0.9, s.p) * Math.PI * 0.75;
  const elev = Math.max(0.12, s.elev);
  rig.off = new THREE.Vector3(Math.sin(az) * big * 1.2, elev * big * 1.4 + big * 0.15, Math.cos(az) * big * 0.7 + big * 0.2);
  rig.sun.position.copy(rig.off);
  const warm = 1 - Math.min(1, s.elev * 1.6);
  const sunCol = new THREE.Color('#fff6e8').lerp(new THREE.Color('#ffa860'), warm);
  rig.sun.color.copy(sunCol);
  rig.sun.intensity = indoor ? 1.9 : lerp(1.3, 2.8, Math.min(1, s.elev * 1.5)) * (1 - s.after * 0.8);
  rig.hemi.intensity = indoor ? 1.55 : lerp(1.25, 1.6, Math.min(1, s.elev * 1.4)) * (1 - s.after * 0.45);
  rig.hemi.color.copy(new THREE.Color('#ffffff').lerp(new THREE.Color('#ffe0c4'), warm * 0.6).lerp(new THREE.Color('#9aa3d8'), s.after));
  const bg = indoor ? new THREE.Color('#efe9e1') : skyColor(s.p, s.after);
  scene.background = bg; if (scene.fog) scene.fog.color.copy(bg);
  return bg;
}
