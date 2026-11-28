// The time of day for the preview dioramas (components/PreviewDiorama.tsx, SceneView.setTimeOfDay), on top of the
// player's sun (player/util.ts sunAt). The player's day ends at dusk; the previews loop through the night too, so
// here the night lasts from dusk until shortly before sunrise, and dawn fades it out again.
import { clamp, sunAt } from '../player/util.ts';

const DAWN_H = 5.1;    // the player's sunrise (sunAt)
const DAWN_FADE_H = 1.5;   // as long as the evening's dusk (sunAt: 1.2 h), so night turns into day gently

/** sunAt(t), with `after` (0 day, 1 night) also covering the hours after midnight until dawn. t in minutes, any
 *  value: it wraps around the day. */
export function dayLight(t: number) {
  const m = ((t % 1440) + 1440) % 1440;
  const s = sunAt(m);
  const after = s.h < DAWN_H ? clamp((DAWN_H - s.h) / DAWN_FADE_H, 0, 1) : s.after;
  return { ...s, after };
}

/** The clock's label: as the player's (sunLabel), with the night as "Night". */
export function dayPart(t: number): string {
  const s = dayLight(t), h = s.h;
  if (s.after > 0.6) return 'Night';
  return h < 11.5 ? 'Morning' : h < 15 ? 'Midday' : h < 18.5 ? 'Afternoon' : h < 21.2 ? 'Golden hour' : 'Dusk';
}
