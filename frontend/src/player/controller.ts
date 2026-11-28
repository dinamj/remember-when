// The player's state and the walkthrough: the playhead, play and pause, the narrator line, the open photo, and the
// lean-back tour through the day (cold open, each place and its photos, the trips, the closing line).
// with the same order, timings (PLAYER_RULES) and cancel tokens. It drives the three.js engine and publishes a
// snapshot that the React components render (subscribe / getSnapshot, for useSyncExternalStore).
//
// The award ceremony is step 6: at the end of the walkthrough the controller calls onEpisodeEnd() and sets `ended`.
import type { EpisodeModel, PPole } from './episode.ts';
import { placeAt } from './episode.ts';
import type { PlayerEngine } from './engine/PlayerEngine.ts';
import { RULES, tripMs } from './rules.ts';
import { clamp, ease, lerp, reduceMotion, sleep } from './util.ts';

export interface PlayerUi {
  /** the playhead, minutes of the day */
  t: number;
  playing: boolean;
  /** what the walkthrough is at: 'map' or a place id */
  view: string;
  /** the scene the stage shows: 'map' or a place id */
  active: string;
  photo: { pole: PPole; k: number } | null;
  subtitle: { who: string; text: string; seq: number };
  /** the stage fades out between scenes */
  fade: boolean;
  voice: boolean;
  hover: { text: string; x: number; y: number } | null;
  toast: { text: string; seq: number } | null;
  /** the walkthrough reached the end (the ceremony, from step 6 on) */
  ended: boolean;
}

export class PlayerController {
  readonly M: EpisodeModel;
  private engine: PlayerEngine | null = null;
  private ui: PlayerUi;
  private listeners = new Set<() => void>();
  private token = 0;
  private syncTimer = 0;
  private disposed = false;
  private readonly onEpisodeEnd: () => void;

  constructor(model: EpisodeModel, opts: { onEpisodeEnd?: () => void } = {}) {
    this.M = model;
    this.onEpisodeEnd = opts.onEpisodeEnd ?? (() => {});
    this.ui = { t: model.DAY.start, playing: false, view: 'map', active: 'map', photo: null, subtitle: { who: 'Narrator', text: '', seq: 0 },
      fade: false, voice: false, hover: null, toast: null, ended: false };
  }

  /* ------------------------------------------------------------ store */
  subscribe = (fn: () => void) => { this.listeners.add(fn); return () => { this.listeners.delete(fn); }; };
  getSnapshot = () => this.ui;
  private set(patch: Partial<PlayerUi>) {
    if (this.disposed) return;
    this.ui = { ...this.ui, ...patch };
    this.listeners.forEach((fn) => fn());
  }

  /** Connect the engine and show the map at the start of the day. */
  attach(engine: PlayerEngine): void {
    this.engine = engine;
    this.setTime(this.M.DAY.start);
    this.showMap(true);
    this.setSubtitle('Narrator', 'Press play to watch “' + this.M.dayName + '”, or explore it yourself.');
  }

  dispose(): void {
    this.token++;
    clearTimeout(this.syncTimer);
    if ('speechSynthesis' in window) speechSynthesis.cancel();
    this.disposed = true;
    this.engine = null;
    this.listeners.clear();
  }

  private get E(): PlayerEngine {
    if (!this.engine) throw new Error('player engine not attached');
    return this.engine;
  }

  /* ------------------------------------------------------------ state */
  setTime(t: number): void {
    const tt = clamp(t, this.M.DAY.start, this.M.DAY.end);
    this.engine?.setTime(tt);
    this.set({ t: tt });
  }

  private setFollow(on: boolean) { if (this.engine) this.engine.follow = on; }
  private setPlaying(on: boolean) { if (this.engine) this.engine.playing = on; this.set({ playing: on }); }

  /** The narrator line under the stage; read out when the voice is on. */
  setSubtitle(who: string, text: string): void {
    this.set({ subtitle: { who, text, seq: this.ui.subtitle.seq + 1 } });
    if (this.ui.voice && 'speechSynthesis' in window && who === 'Narrator') {
      try {
        speechSynthesis.cancel(); const u = new SpeechSynthesisUtterance(text.replace(/[“”]/g, '')); u.rate = 0.95; u.pitch = 0.85;
        const v = speechSynthesis.getVoices().find((x) => /en-GB/.test(x.lang)) || speechSynthesis.getVoices().find((x) => /^en/.test(x.lang)); if (v) u.voice = v;
        speechSynthesis.speak(u);
      } catch { /* no voice */ }
    }
  }

  toast(text: string): void { this.set({ toast: { text, seq: (this.ui.toast?.seq ?? 0) + 1 } }); }

  toggleVoice(): void {
    const voice = !this.ui.voice; this.set({ voice });
    this.toast(voice ? 'Narrator voice on' : 'Narrator voice off');
    if (!voice && 'speechSynthesis' in window) speechSynthesis.cancel();
  }

  setHover(h: PlayerUi['hover']): void { if (h || this.ui.hover) this.set({ hover: h }); }

  /* ------------------------------------------------------------ views */
  private async fadeSwap(fn: () => void) {
    this.set({ fade: true }); await sleep(reduceMotion() ? 0 : 420);
    if (this.disposed) return;
    fn(); await sleep(60); this.set({ fade: false });
  }

  showMap(instant?: boolean): Promise<void> {
    this.set({ view: 'map' }); this.closePhoto();
    if (instant) { this.E.mapInstant(); this.set({ active: 'map' }); return Promise.resolve(); }
    return new Promise((res) => { void this.fadeSwap(() => { this.set({ active: 'map' }); this.E.mapFly().then(res); }); });
  }

  async enterPlace(id: string, quick?: boolean): Promise<void> {
    if (this.ui.view === id) return;
    this.closePhoto(); this.setFollow(false);
    if (this.ui.ended) this.set({ ended: false });
    if (this.E.active === 'map' && !quick) await this.E.flyToTile(id);
    if (this.disposed) return;
    this.set({ view: id });
    await new Promise<void>((res) => { void this.fadeSwap(() => { this.set({ active: id }); this.E.placeFly(id, !!quick).then(res); }); });
  }

  openPhoto(pole: PPole, k: number): void {
    const ph = pole.photos[k];
    this.set({ photo: { pole, k } });
    this.engine?.highlightPole(pole);
    if (!this.ui.playing) this.setSubtitle('Narrator', ph.line);
  }

  closePhoto(): void {
    if (this.ui.photo) this.set({ photo: null });
    this.engine?.highlightPole(null);
  }

  private syncViewToTime() {
    clearTimeout(this.syncTimer);
    this.syncTimer = window.setTimeout(() => {
      const pl = placeAt(this.M, this.ui.t);
      if (pl && this.ui.view !== pl.id) void this.enterPlace(pl.id, true);
      else if (!pl && this.ui.view !== 'map') void this.showMap();
    }, 250);
  }

  /* ------------------------------------------------------------ user actions */
  /** The timeline: pointer down or drag at time t. */
  scrubTo(t: number, first: boolean): void {
    if (first) { this.pause(); if (this.ui.ended) this.set({ ended: false }); }
    this.setTime(t); this.syncViewToTime();
  }

  clickPole(pole: PPole): void { this.pause(); this.setTime(pole.photos[0].time); this.openPhoto(pole, 0); }

  clickPlace(id: string): void {
    const pl = this.M.places.find((p) => p.id === id); if (!pl) return;
    this.pause(); this.setTime(pl.from + 5); void this.enterPlace(pl.id);
  }

  /** The user turned or zoomed the camera. */
  userMoved(): void { if (this.ui.playing) this.pause(); }

  backToMap(): void { this.pause(); void this.showMap(); }

  /** The photo panel: close, step to another photo of the pole. */
  panelClose(): void { this.pause(); this.closePhoto(); }
  panelGo(k: number): void {
    const p = this.ui.photo; if (!p || k < 0 || k >= p.pole.photos.length) return;
    this.pause(); this.openPhoto(p.pole, k);
  }

  togglePlay(): void { if (this.ui.playing) this.pause(); else void this.play(); }

  nextChapter(): void {
    this.pause();
    const nx = this.M.places.find((pl) => pl.from > this.ui.t + 1);
    if (nx) { this.setTime(nx.from + 5); void this.enterPlace(nx.id); } else { this.setTime(this.M.DAY.end); this.end(); }
  }

  prevChapter(): void {
    this.pause();
    const P = this.M.places, cur = placeAt(this.M, this.ui.t);
    const idx = cur ? P.indexOf(cur) - 1 : P.filter((pl) => pl.to < this.ui.t).length - 1;
    if (idx >= 0) { this.setTime(P[idx].from + 5); void this.enterPlace(P[idx].id); } else { this.setTime(this.M.DAY.start); void this.showMap(); }
  }

  /** "Watch again" at the end. */
  watchAgain(): void {
    this.set({ ended: false });
    this.setTime(this.M.DAY.start); void this.showMap().then(() => this.play());
  }

  /** Escape: close the photo. */
  escape(): void { if (this.ui.photo) this.closePhoto(); }

  /* ------------------------------------------------------------ walkthrough */
  private animateTime(to: number, dur: number, tok: number): Promise<boolean> {
    return new Promise((res) => {
      const from = this.ui.t, start = performance.now(), d = reduceMotion() ? 1 : dur;
      const step = (now: number) => {
        if (tok !== this.token) return res(false);
        const f = Math.min(1, (now - start) / d); this.setTime(lerp(from, to, ease(f)));
        if (f < 1) requestAnimationFrame(step); else res(true);
      };
      requestAnimationFrame(step);
    });
  }

  private async wait(ms: number, tok: number): Promise<boolean> {
    const end = performance.now() + ms;
    while (performance.now() < end) { if (tok !== this.token) return false; await sleep(60); }
    return tok === this.token;
  }

  async play(): Promise<void> {
    if (this.ui.playing || !this.engine) return;
    if (this.ui.ended) this.set({ ended: false });
    const { DAY, places: PLACES, travels: TRAVELS, ep } = this.M;
    this.setPlaying(true); const tok = ++this.token;
    if (this.ui.t >= DAY.end - 1) { this.setTime(DAY.start); if (this.ui.view !== 'map') await this.showMap(); }
    try {
      if (this.ui.t < PLACES[0].from) {
        if (this.ui.view !== 'map') await this.showMap();
        this.setSubtitle('Narrator', ep.cold_open.text);
        if (!await this.animateTime(PLACES[0].from, RULES.coldOpenMs, tok)) return;
      }
      for (let pi = 0; pi < PLACES.length; pi++) {
        const pl = PLACES[pi];
        if (this.ui.t <= pl.to && this.ui.t >= pl.from - 10) {
          if (this.ui.view !== pl.id) { this.setSubtitle('Narrator', pl.intro.text); await this.enterPlace(pl.id); if (tok !== this.token) return; }
          for (const po of pl.poles) {
            for (let k = 0; k < po.photos.length; k++) {
              const ph = po.photos[k]; if (ph.time < this.ui.t - 1) continue;
              const fly = this.E.flyToPhoto(ph); const tm = this.animateTime(ph.time, RULES.photoClockMs, tok);
              await Promise.all([fly, tm]); if (tok !== this.token) return;
              this.openPhoto(po, k); this.setSubtitle('Narrator', ph.line);
              if (!await this.wait(Math.max(RULES.photoMinMs, ph.seconds * 1000), tok)) return;   // the line's estimated length
            }
          }
          this.closePhoto();
        }
        if (pi < PLACES.length - 1 && this.ui.t < TRAVELS[pi].to) {
          if (this.ui.view !== 'map') { await this.showMap(); if (tok !== this.token) return; }
          if (!await this.travelTour(tok, pi)) return;
        }
      }
      await this.showMap(); if (tok !== this.token) return;
      this.setSubtitle('Narrator', ep.closing.text);
      if (!await this.animateTime(DAY.end, RULES.closingMs, tok)) return;
      this.setPlaying(false);
      this.end();
    } finally {
      if (tok === this.token && this.engine) { this.setPlaying(false); this.setFollow(false); this.engine.setControlsEnabled(true); }
    }
  }

  // Google-Earth-style trip: the camera dives to the start and follows the group along the real route
  private async travelTour(tok: number, gi: number): Promise<boolean> {
    const G = this.M.travels[gi];
    await this.E.flyToRoute(Math.max(this.ui.t, G.from + 0.5)); if (tok !== this.token) return false;
    this.setFollow(true);
    for (let i = G.legs[0]; i <= G.legs[1]; i++) {   // this gap's legs
      if (this.ui.t >= this.M.legT[i][1]) continue;
      this.setSubtitle('Narrator', this.M.legLines[i]);
      if (!await this.animateTime(this.M.legT[i][1], tripMs(this.M.routes[i].m), tok)) return false;   // longer routes take a bit longer
    }
    if (!await this.animateTime(G.to, RULES.tripSettleMs, tok)) return false;
    this.setFollow(false);
    return true;
  }

  pause(): void {
    this.setFollow(false);
    if (!this.ui.playing) return;
    this.token++; this.setPlaying(false);
    this.engine?.setControlsEnabled(true, true);
    this.setSubtitle('Paused', 'Explore on your own: drag the timeline, click a place or a violet pole. Press play to continue.');
    if ('speechSynthesis' in window) speechSynthesis.cancel();
  }

  /** The end of the walkthrough, where the award ceremony starts (step 6). */
  private end(): void {
    this.pause(); this.closePhoto(); this.setFollow(false);
    this.set({ ended: true });
    this.onEpisodeEnd();
  }
}
