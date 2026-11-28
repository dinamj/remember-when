// The ceremony's sounds, synthesised with WebAudio: a drumroll and a fanfare. Only when the player's sound is on.
type Ctor = typeof AudioContext;
let actx: AudioContext | null = null;

function audio(on: boolean): AudioContext | null {
  if (!on) return null;
  try {
    const C = (window.AudioContext || (window as unknown as { webkitAudioContext?: Ctor }).webkitAudioContext) as Ctor | undefined;
    if (!C) return null;
    actx = actx || new C();
    if (actx.state === 'suspended') void actx.resume();
    return actx;
  } catch { return null; }
}

/** Filtered noise hits, 24 a second, getting louder. */
export function sfxDrumroll(on: boolean, sec: number): void {
  const a = audio(on); if (!a) return;
  const len = Math.floor(sec * a.sampleRate), buf = a.createBuffer(1, len, a.sampleRate), d = buf.getChannelData(0);
  for (let i = 0; i < len; i++) { const t = i / a.sampleRate, hit = (t * 24) % 1; d[i] = (Math.random() * 2 - 1) * Math.exp(-hit * 10) * (0.25 + 0.6 * t / sec); }
  const s = a.createBufferSource(); s.buffer = buf;
  const f = a.createBiquadFilter(); f.type = 'bandpass'; f.frequency.value = 850; f.Q.value = 0.6;
  const g = a.createGain(); g.gain.value = 0.55;
  s.connect(f).connect(g).connect(a.destination); s.start();
}

/** A short rising fanfare; big: the longer one for first place. */
export function sfxFanfare(on: boolean, big: boolean): void {
  const a = audio(on); if (!a) return;
  const notes: [number, number][] = big ? [[523, 0], [659, 0.14], [784, 0.28], [1047, 0.44], [784, 0.62], [1047, 0.76]] : [[523, 0], [659, 0.12], [784, 0.24], [1047, 0.38]];
  notes.forEach(([fq, t0], i) => {
    const o = a.createOscillator(), g = a.createGain(); o.type = 'triangle'; o.frequency.value = fq;
    const t = a.currentTime + t0;
    g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(0.16, t + 0.02); g.gain.exponentialRampToValueAtTime(0.001, t + (i === notes.length - 1 ? 1 : 0.3));
    o.connect(g).connect(a.destination); o.start(t); o.stop(t + 1.1);
  });
}
