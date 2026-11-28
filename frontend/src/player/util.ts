// Small helpers of the player, and the time of day.
import * as THREE from 'three';

export const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(b, v));
export const lerp = (a: number, b: number, t: number) => a + (b - a) * t;
export const ease = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
export const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));
export const reduceMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/** "HH:MM" to minutes of the day. */
export const T = (s: string) => { const [h, m] = s.split(':').map(Number); return h * 60 + m; };
/** Minutes of the day to "HH:MM". */
export const fmt = (t: number) => String(Math.floor(t / 60)).padStart(2, '0') + ':' + String(Math.floor(t % 60)).padStart(2, '0');

/* time of day: sun position, colour and sky follow the playhead */
export function sunAt(t: number) {
  const h = t / 60, rise = 5.1, set = 21.2;
  const p = clamp((h - rise) / (set - rise), 0, 1);
  const elev = Math.sin(Math.PI * p);
  const after = h > set ? clamp((h - set) / 1.2, 0, 1) : 0;
  return { p, elev, after, h };
}

const SKY: [number, string][] = [[0, '#f3ead2'], [0.25, '#f6f1e3'], [0.55, '#f7efe0'], [0.8, '#f4d9b9'], [0.95, '#efb98f'], [1, '#c9b8cc']];
export function skyColor(p: number, after: number): THREE.Color {
  let c = new THREE.Color(SKY[SKY.length - 1][1]);
  for (let i = 0; i < SKY.length - 1; i++) if (p >= SKY[i][0] && p <= SKY[i + 1][0]) { const f = (p - SKY[i][0]) / (SKY[i + 1][0] - SKY[i][0]); c = new THREE.Color(SKY[i][1]).lerp(new THREE.Color(SKY[i + 1][1]), f); }
  if (after > 0) c.lerp(new THREE.Color('#5d5f86'), after);
  return c;
}

/** The clock's label under the time. */
export function sunLabel(t: number, indoor: boolean): string {
  const s = sunAt(t), hh = t / 60;
  return (indoor ? 'Indoors · ' : '') + (s.after > 0.3 ? 'After sunset' : hh < 11.5 ? 'Morning' : hh < 15 ? 'Midday' : hh < 18.5 ? 'Afternoon' : hh < 21.2 ? 'Golden hour' : 'Dusk');
}
