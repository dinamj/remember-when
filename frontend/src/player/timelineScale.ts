// The timeline's place-first scale: not linear in time. Every place's block is at least wide enough for
// its name (cut with "…" past a cap) and its two times; the rest of the width goes to places and trips by how long
// they last, places counting double. Within a block the scale is linear in that block's own time, so the playhead,
// the photo dots and dragging all use x() and t() from here. A day whose minimums don't fit gets a wider scale
// (the timeline scrolls sideways) instead of blocks below their minimum; before that, names get shorter.
import type { EpisodeModel, PPlace } from './episode.ts';
import { fmt } from './util.ts';

export interface Seg {
  kind: 'place' | 'trip' | 'edge';
  t0: number; t1: number;
  /** px from the left of the scale */
  x0: number; x1: number;
  place?: PPlace;
}

export interface Scale {
  segs: Seg[];
  /** the scale's whole width, px: the space given, or more when the minimums need it */
  width: number;
  x(t: number): number;
  t(x: number): number;
}

export interface ScaleOpts {
  /** the widest a place's minimum gets for a long name (its name is cut with "…" beyond) */
  placeMax: number;
  /** a trip's minimum: the way stays visible */
  tripMin: number;
  /** the time before the first place and after the last */
  edgeMin: number;
  /** a block's minimum for its name, px (text width plus padding) */
  nameW: (name: string) => number;
  /** a time label's width, px */
  timeW: number;
}

const WEIGHT = { place: 2, trip: 1, edge: 0.5 } as const;

export function buildScale(M: EpisodeModel, avail: number, o: ScaleOpts): Scale {
  const { DAY, places: P } = M;
  const raw: Omit<Seg, 'x0' | 'x1'>[] = [];
  if (P.length && DAY.start < P[0].from) raw.push({ kind: 'edge', t0: DAY.start, t1: P[0].from });
  P.forEach((pl, i) => {
    raw.push({ kind: 'place', t0: pl.from, t1: pl.to, place: pl });
    if (i < P.length - 1) raw.push({ kind: 'trip', t0: pl.to, t1: Math.max(pl.to, P[i + 1].from) });
  });
  if (P.length && P[P.length - 1].to < DAY.end) raw.push({ kind: 'edge', t0: P[P.length - 1].to, t1: DAY.end });
  if (!raw.length) raw.push({ kind: 'edge', t0: DAY.start, t1: DAY.end });

  const floor = o.timeW + 12;   // a place block never gets narrower than its own time label (and a bit)
  const min = raw.map((s) => s.kind === 'place' ? Math.max(floor, Math.min(o.placeMax, o.nameW(s.place!.name))) : s.kind === 'trip' ? o.tripMin : o.edgeMin);
  // too little room: names get shorter first, the longest first (one cap for all, as high as fits), and only at the
  // floor does the scale get wider than the room (it scrolls)
  const sum = (cap: number) => raw.reduce((a, s, i) => a + (s.kind === 'place' ? Math.max(floor, Math.min(cap, min[i])) : min[i]), 0);
  if (sum(Infinity) > avail) {
    let lo = floor, hi = Math.max(floor, ...min);
    for (let k = 0; k < 30; k++) { const c = (lo + hi) / 2; if (sum(c) > avail) hi = c; else lo = c; }
    raw.forEach((s, i) => { if (s.kind === 'place') min[i] = Math.max(floor, Math.min(lo, min[i])); });
  }
  const w = raw.map((s) => Math.max(0, s.t1 - s.t0) * WEIGHT[s.kind]);
  const minSum = min.reduce((a, b) => a + b, 0);
  const width = Math.max(avail, Math.ceil(minSum - 0.5));
  // fill by weight; a segment that would get less than its minimum gets its minimum, and the rest is shared again
  const size = [...min], fixed = raw.map(() => width <= minSum);
  for (let pass = 0; pass < raw.length + 1; pass++) {
    const free = width - min.reduce((a, m, i) => a + (fixed[i] ? m : 0), 0);
    const ws = w.reduce((a, x, i) => a + (fixed[i] ? 0 : x), 0), n = fixed.filter((f) => !f).length;
    let changed = false;
    raw.forEach((_, i) => {
      if (fixed[i]) return;
      const s = ws > 0 ? (w[i] / ws) * free : free / n;
      if (s < min[i]) { fixed[i] = true; size[i] = min[i]; changed = true; } else size[i] = s;
    });
    if (!changed) break;
  }
  let x = 0;
  const segs: Seg[] = raw.map((s, i) => { const g = { ...s, x0: x, x1: x + size[i] }; x += size[i]; return g; });

  return {
    segs, width,
    x(t) {
      if (t <= segs[0].t0) return 0;
      const g = segs.find((s) => t <= s.t1) ?? segs[segs.length - 1];
      return g.t1 > g.t0 ? g.x0 + (Math.min(t, g.t1) - g.t0) / (g.t1 - g.t0) * (g.x1 - g.x0) : g.x1;
    },
    t(px) {
      const g = segs.find((s) => px <= s.x1) ?? segs[segs.length - 1];
      return g.x1 > g.x0 ? g.t0 + Math.max(0, Math.min(1, (px - g.x0) / (g.x1 - g.x0))) * (g.t1 - g.t0) : g.t0;
    },
  };
}

export interface EdgeLabel { x: number; text: string }

/** The times on the blocks' edges: each place's arrival on its left edge and departure on its right, centred there.
 *  Two that would touch across a short trip become one ("15:40 · 15:55") in the trip's middle; if even that doesn't
 *  fit, the departure is left out. An arrival that only just touches the one before moves right a little. Never overlapping, kept inside the scale. textW: a label's width, px. */
export function edgeLabels(S: Scale, textW: (s: string) => number, gap = 6): EdgeLabel[] {
  type L = { x: number; text: string; arr: boolean; l: number; r: number };
  const box = (x: number, text: string, arr: boolean): L => {
    const w = textW(text), l = Math.min(Math.max(0, x - w / 2), S.width - w);
    return { x, text, arr, l, r: l + w };
  };
  const out: L[] = [];
  const fits = (a: L | undefined, b: L) => !a || a.r + gap <= b.l;
  // an arrival that only just touches the label before it moves right a little (at most 40% of its width), off the
  // edge's exact middle; null when that isn't enough
  const nudged = (a: L | undefined, b: L): L | null => {
    const need = a ? a.r + gap - b.l : 0;
    return need <= 0 ? b : b.arr && need <= (b.r - b.l) * 0.4 && b.r + need <= S.width ? { ...b, l: b.l + need, r: b.r + need } : null;
  };
  for (const g of S.segs) {
    if (g.kind !== 'place') continue;
    for (const L of [box(g.x0, fmt(g.t0), true), box(g.x1, fmt(g.t1), false)]) {
      const prev = out[out.length - 1];
      if (fits(prev, L)) { out.push(L); continue; }
      if (prev && !prev.arr && L.arr) {
        // a departure and the next arrival, across a short trip
        const m = box((prev.x + L.x) / 2, prev.text === L.text ? L.text : prev.text + ' · ' + L.text, true);
        if (fits(out[out.length - 2], m)) { out[out.length - 1] = m; continue; }
        const alone = nudged(out[out.length - 2], L);   // the arrival wins over the departure
        if (alone) { out[out.length - 1] = alone; continue; }
      }
      const n = nudged(prev, L);
      if (n) { out.push(n); continue; }
      // otherwise this one is left out
    }
  }
  return out.map(({ l, r, text }) => ({ x: (l + r) / 2, text }));
}
