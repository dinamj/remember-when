// The narrator's voice: the Gradium clips the build recorded for the episode's lines (backend/services/voice.py), one
// per line, found by the line's text. Each clip is fetched and decoded once and plays through the player's shared
// audio output (sfx.ts), so "Save as video" records it too. A browser that can't decode it (Ogg Opus) plays it with a
// plain <audio> element instead (heard, but not in a recording).
import { audioOut } from './sfx.ts';

export interface Clip { url: string; seconds: number }

export class NarratorVoice {
  private readonly clips: Record<string, Clip>;
  private readonly buffers = new Map<string, Promise<AudioBuffer | null>>();
  private src: AudioBufferSourceNode | null = null;
  private el: HTMLAudioElement | null = null;
  private seq = 0;

  constructor(clips: Record<string, Clip>) { this.clips = clips; }

  /** whether the episode has any clips */
  get has(): boolean { return Object.keys(this.clips).length > 0; }

  clip(text: string): Clip | undefined { return this.clips[text]; }

  /** Fetches and decodes every clip ahead (an episode is about 2 MB), so lines start without a gap. */
  preload(): void { Object.values(this.clips).forEach((c) => void this.load(c.url)); }

  private load(url: string): Promise<AudioBuffer | null> {
    let p = this.buffers.get(url);
    if (!p) {
      p = fetch(url).then((r) => (r.ok ? r.arrayBuffer() : Promise.reject(new Error(String(r.status)))))
        .then((b) => { const a = audioOut(); return a ? a.ctx.decodeAudioData(b) : null; })
        .catch(() => null);
      this.buffers.set(url, p);
    }
    return p;
  }

  /** Plays the line's clip, stopping the one before. A line without a clip only stops it. */
  async play(text: string): Promise<void> {
    this.stop();
    const c = this.clips[text]; if (!c) return;
    const seq = this.seq, a = audioOut(), buf = await this.load(c.url);
    if (seq !== this.seq) return;   // another line, or stop(), came first
    if (a && buf) {
      const s = a.ctx.createBufferSource(); s.buffer = buf; s.connect(a.out); s.start(); this.src = s;
    } else {
      this.el = new Audio(c.url); void this.el.play().catch(() => {});
    }
  }

  stop(): void {
    this.seq++;
    try { this.src?.stop(); } catch { /* already ended */ }
    this.src = null;
    if (this.el) { this.el.pause(); this.el = null; }
  }
}
