// The narrator's voice: the Gradium clips the build recorded for the episode's lines (backend/services/voice.py), one
// per line, found by the line's text. Each clip is fetched and decoded once and plays through the player's shared
// audio output (sfx.ts). A browser that can't decode Ogg Opus itself (iOS 18 Safari)
// gets it decoded in WebAssembly (decodeOgg); only without Web Audio does a plain <audio> element play it.
import { audioOut, holdAudio, isMuted } from './sfx.ts';

export interface Clip { url: string; seconds: number }

/** Ogg Opus in WebAssembly, for browsers that can't decode it themselves (iOS 18 Safari: EncodingError). Loaded only
 *  then (about 112 KB), and once for all clips. One decoder, so the clips (all preloaded at once) take turns. */
let oggDecoder: Promise<import('ogg-opus-decoder').OggOpusDecoder> | null = null;
let oggTurn: Promise<unknown> = Promise.resolve();
function decodeOgg(ctx: BaseAudioContext, bytes: Uint8Array): Promise<AudioBuffer> {
  oggDecoder = oggDecoder || import('ogg-opus-decoder').then(async ({ OggOpusDecoder }) => { const d = new OggOpusDecoder(); await d.ready; return d; });
  const run = oggTurn.catch(() => {}).then(async () => {
    const d = await oggDecoder!;
    await d.reset();   // each clip is a file of its own
    const { channelData, samplesDecoded, sampleRate } = await d.decodeFile(bytes);
    if (!samplesDecoded) throw new Error('no audio');
    const buf = ctx.createBuffer(channelData.length, samplesDecoded, sampleRate);
    channelData.forEach((c, i) => buf.copyToChannel(c, i));
    return buf;
  });
  oggTurn = run;
  return run;
}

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
        .then(async (b) => {
          const a = audioOut(); if (!a) return null;
          const bytes = new Uint8Array(b.slice(0));   // decodeAudioData detaches its buffer; the fallback needs the bytes
          try { return await a.ctx.decodeAudioData(b); } catch { return decodeOgg(a.ctx, bytes); }
        })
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
      // a context still waking up (the first line after the page loaded) would swallow the clip's first moment
      if (a.ctx.state !== 'running') { await a.ctx.resume().catch(() => {}); if (seq !== this.seq) return; }
      const s = a.ctx.createBufferSource(); s.buffer = buf; s.connect(a.out); s.start(); this.src = s;
    } else {
      this.el = new Audio(c.url); this.el.muted = isMuted(); void this.el.play().catch(() => {});
    }
  }

  /** The fallback's audio element follows the sound button (Web Audio clips go through the muted output). */
  mute(m: boolean): void { if (this.el) this.el.muted = m; }

  /** Holds the clip where it is (and the ceremony's sounds), or lets it go on. */
  hold(held: boolean): void {
    holdAudio(held);
    if (this.el) { if (held) this.el.pause(); else void this.el.play().catch(() => {}); }
  }

  stop(): void {
    this.seq++;
    try { this.src?.stop(); } catch { /* already ended */ }
    this.src = null;
    if (this.el) { this.el.pause(); this.el = null; }
  }
}
