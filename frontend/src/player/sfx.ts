// The player's sound: one AudioContext with one output (the speakers); the ceremony's sounds (public/sfx/) and the
// narrator's clips (voice.ts) play through it, so the iPhone's silent-switch handling and the pause cover both.
type Ctor = typeof AudioContext;
let actx: AudioContext | null = null;
let master: GainNode | null = null;

/** The shared context and its output node (made on first use; resumed, as browsers start it suspended). */
export function audioOut(): { ctx: AudioContext; out: GainNode } | null {
  try {
    const C = (window.AudioContext || (window as unknown as { webkitAudioContext?: Ctor }).webkitAudioContext) as Ctor | undefined;
    if (!C) return null;
    // iPhone: Web Audio is muted by the ringer switch unless the page asks for media playback (Safari 16.4+)
    const session = (navigator as unknown as { audioSession?: { type: string } }).audioSession;
    if (session && session.type !== 'playback') session.type = 'playback';
    actx = actx || new C();
    if (!master) { master = actx.createGain(); master.connect(actx.destination); }
    if (actx.state === 'suspended') void actx.resume();
    return { ctx: actx, out: master };
  } catch { return null; }
}

/** Holds all the player's sound where it is (the ceremony's pause), or lets it go on. */
export function holdAudio(held: boolean): void {
  if (actx) void (held ? actx.suspend() : actx.resume()).catch(() => {});
}

/** The ceremony's sounds: short recordings under CC0 in public/sfx/ (README there: sources, licence, how they were
 *  made), about 9 dB quieter than the narrator. They replaced the synthesised drumroll and fanfare. */
export type Sfx = 'buildup' | 'reveal' | 'buildup-star' | 'reveal-star';
const SFX: Sfx[] = ['buildup', 'reveal', 'buildup-star', 'reveal-star'];
const sfxBuffers = new Map<Sfx, Promise<AudioBuffer | null>>();

function sfxBuffer(name: Sfx): Promise<AudioBuffer | null> {
  let p = sfxBuffers.get(name);
  if (!p) {
    p = fetch(`${import.meta.env.BASE_URL}sfx/${name}.mp3`).then((r) => (r.ok ? r.arrayBuffer() : Promise.reject(new Error(String(r.status)))))
      .then((b) => audioOut()?.ctx.decodeAudioData(b) ?? null)
      .catch(() => { sfxBuffers.delete(name); return null; });   // a failed fetch is tried again next time
    sfxBuffers.set(name, p);
  }
  return p;
}

/** Fetches and decodes the ceremony's sounds ahead (about 115 KB), so they start on the beat. */
export function preloadSfx(): void { SFX.forEach((n) => void sfxBuffer(n)); }

/** Plays one of the ceremony's sounds (on: the sound is on). Not yet loaded: it plays when it is, unless that's more
 *  than half a second late (it would land on the wrong beat). */
export function playSfx(on: boolean, name: Sfx): void {
  if (!on) return;
  const a = audioOut(); if (!a) return;
  const asked = performance.now();
  void sfxBuffer(name).then((buf) => {
    if (!buf || performance.now() - asked > 500) return;
    const s = a.ctx.createBufferSource(); s.buffer = buf; s.connect(a.out); s.start();
  });
}
