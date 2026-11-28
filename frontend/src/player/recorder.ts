// "Save as video": records the stage while the episode plays, with canvas.captureStream and MediaRecorder. Each frame
// the engine has drawn is copied into a canvas of our own with the narrator's line on top (the subtitle is HTML, so it
// would be missing from the 3D canvas alone). With a sound stream (the player's audio output, sfx.recordTap), the
// narrator's voice and the ceremony's sounds are recorded too.
import type { PlayerEngine } from './engine/PlayerEngine.ts';

const MIMES = ['video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm', 'video/mp4'];
const SOUND_MIMES = ['video/webm;codecs=vp9,opus', 'video/webm;codecs=vp8,opus', 'video/mp4;codecs=avc1,mp4a.40.2'];

/** Whether this browser can record a canvas. */
export function canRecord(): boolean {
  return typeof MediaRecorder !== 'undefined' && typeof HTMLCanvasElement !== 'undefined' && 'captureStream' in HTMLCanvasElement.prototype
    && MIMES.some((m) => MediaRecorder.isTypeSupported(m));
}

/** "Wild Berlin: The Saturday Migration" → "wild-berlin-the-saturday-migration" */
export const slugify = (s: string) => s.toLowerCase().normalize('NFKD').replace(/[̀-ͯ]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'episode';

export class EpisodeRecorder {
  readonly mime: string;
  readonly ext: string;
  /** the video has a sound track */
  readonly hasSound: boolean;
  private readonly comp: HTMLCanvasElement;
  private readonly g: CanvasRenderingContext2D;
  private readonly rec: MediaRecorder;
  private readonly chunks: Blob[] = [];
  private readonly engine: PlayerEngine;
  private readonly line: () => { who: string; text: string };
  private t0 = 0;

  constructor(engine: PlayerEngine, line: () => { who: string; text: string }, sound: MediaStream | null = null) {
    this.engine = engine; this.line = line;
    const src = engine.canvasEl, k = Math.min(1, 1280 / (src.width || 1280));
    this.comp = document.createElement('canvas');
    // even sizes: some encoders refuse odd ones
    this.comp.width = Math.max(2, Math.round(src.width * k / 2) * 2); this.comp.height = Math.max(2, Math.round(src.height * k / 2) * 2);
    this.g = this.comp.getContext('2d')!;
    const withSound = !!sound?.getAudioTracks().length && SOUND_MIMES.some((m) => MediaRecorder.isTypeSupported(m));
    this.mime = (withSound ? SOUND_MIMES : MIMES).find((m) => MediaRecorder.isTypeSupported(m)) || 'video/webm';
    this.ext = this.mime.startsWith('video/mp4') ? 'mp4' : 'webm';
    this.hasSound = withSound;
    const stream = this.comp.captureStream(30);
    if (withSound) sound!.getAudioTracks().forEach((t) => stream.addTrack(t));
    this.rec = new MediaRecorder(stream, { mimeType: this.mime, videoBitsPerSecond: 6_000_000 });
    this.rec.ondataavailable = (e) => { if (e.data.size) this.chunks.push(e.data); };
  }

  start(): void {
    this.draw(this.engine.canvasEl);
    this.engine.onFrame = (c) => this.draw(c);
    this.rec.start(1000); this.t0 = performance.now();
  }

  /** Seconds recorded so far. */
  get seconds(): number { return this.t0 ? (performance.now() - this.t0) / 1000 : 0; }

  /** Stops and hands back the video. */
  stop(): Promise<Blob> {
    this.engine.onFrame = null;
    return new Promise((res) => {
      this.rec.onstop = () => res(new Blob(this.chunks, { type: this.mime.split(';')[0] }));
      if (this.rec.state !== 'inactive') this.rec.stop(); else res(new Blob(this.chunks, { type: this.mime.split(';')[0] }));
    });
  }

  cancel(): void {
    this.engine.onFrame = null;
    this.rec.onstop = null;
    if (this.rec.state !== 'inactive') this.rec.stop();
  }

  /** The stage's frame, and the narrator's line in the subtitle's look (.subtitle in player.css). */
  private draw(src: HTMLCanvasElement) {
    const g = this.g, W = this.comp.width, H = this.comp.height;
    // the stage narrows while the photo panel is open: fit it in without stretching, the stage's colour around it
    const s = Math.min(W / (src.width || W), H / (src.height || H)), dw = src.width * s, dh = src.height * s, dx = (W - dw) / 2, dy = (H - dh) / 2;
    if (dw < W - 1 || dh < H - 1) { g.fillStyle = (src.parentElement && getComputedStyle(src.parentElement).backgroundColor) || '#efe8dc'; g.fillRect(0, 0, W, H); }
    g.drawImage(src, dx, dy, dw, dh);
    const { who, text } = this.line(); if (!text) return;
    const k = dw / (src.clientWidth || dw);   // CSS pixels of the stage → our pixels
    const boxW = Math.min(760, dw / k - 32) * k, padX = 18 * k, padY = 13 * k, fs = 17 * k, lh = fs * 1.45;
    g.font = '600 ' + 11 * k + 'px Inter, Arial'; const whoW = g.measureText(who.toUpperCase()).width + 14 * k;
    g.font = '400 ' + fs + 'px Inter, Arial';
    const maxW = boxW - padX * 2 - whoW, lines: string[] = [];
    let cur = '';
    for (const w of text.split(/\s+/)) { const next = cur ? cur + ' ' + w : w; if (cur && g.measureText(next).width > maxW) { lines.push(cur); cur = w; } else cur = next; }
    if (cur) lines.push(cur);
    const boxH = padY * 2 + lines.length * lh, x = dx + (dw - boxW) / 2, y = dy + dh - 18 * k - boxH;
    g.fillStyle = 'rgba(35,37,42,0.9)'; g.beginPath(); g.roundRect(x, y, boxW, boxH, 16 * k); g.fill();
    g.textBaseline = 'middle';
    g.fillStyle = '#c9bcf7'; g.font = '600 ' + 11 * k + 'px Inter, Arial'; g.fillText(who.toUpperCase(), x + padX, y + padY + lh / 2);
    g.fillStyle = '#f6f3ee'; g.font = '400 ' + fs + 'px Inter, Arial';
    lines.forEach((l, i) => g.fillText(l, x + padX + whoW, y + padY + lh * i + lh / 2));
  }
}
