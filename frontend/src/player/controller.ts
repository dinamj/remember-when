// The player's state and the walkthrough: the playhead, play and pause, the narrator line, the open photo, and the
// lean-back tour through the day (cold open, each place and its photos, the trips, the closing line), then the award
// ceremony and the share screen.
// click handlers of the player), with the same order, timings (PLAYER_RULES) and cancel tokens. It drives the three.js
// engine and publishes a snapshot that the React components render (subscribe / getSnapshot, for useSyncExternalStore).
import type { EpisodeModel, PPhoto, PPole } from './episode.ts';
import { placeAt } from './episode.ts';
import type { PlayerEngine } from './engine/PlayerEngine.ts';
import { canRecord, EpisodeRecorder, slugify } from './recorder.ts';
import { RULES, tripMs } from './rules.ts';
import { recordTap, sfxDrumroll, sfxFanfare } from './sfx.ts';
import { NarratorVoice } from './voice.ts';
import { clamp, ease, lerp, reduceMotion, sleep } from './util.ts';

/** The card on the stage during the ceremony: one award, or the star of the day. */
export interface AwardCard {
  /** the small gold line on top: the award's name, or "Star of the day" */
  kind: string;
  /** the main button: "Next award", "Star of the day" or "See the episode" */
  btn: string;
  title: string;
  color: string;
  why: string;
  /** an award's proof photo */
  photo?: string;
  alt?: string;
  /** the star of the day's card: everyone's awards, in the group's order (no places) */
  rows?: { who: string; name: string; color: string; awards: string[]; star: boolean }[];
}

/** The share overlay at the end. */
export interface ShareUi {
  /** the poster: the last award's photo */
  photo: string;
  note: string;
  /** the progress bar while a video is recorded (percent), or null */
  bar: number | null;
  /** recording: Save and Watch again are off */
  busy: boolean;
}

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
  /** the award ceremony is running (its beats; the stage can stay on after it) */
  ceremony: boolean;
  card: AwardCard | null;
  share: ShareUi | null;
}

export const SHARE_NOTE = 'Everyone in this day gets the same episode.';
const EXPLORE_LINE = 'Explore on your own: drag the timeline, click a place or a violet pole. Press play to continue.';

export class PlayerController {
  readonly M: EpisodeModel;
  private engine: PlayerEngine | null = null;
  private ui: PlayerUi;
  private listeners = new Set<() => void>();
  private token = 0;
  private syncTimer = 0;
  private disposed = false;
  /** the ceremony's cancel token, and its "Next" button while it waits */
  private cerTok = 0;
  private cerNext: (() => void) | null = null;
  /** how far the ceremony is (for the recording's progress): 0 at the start, one per award, one for the star of the day */
  private cerStep = 0;
  private recorder: EpisodeRecorder | null = null;
  private recTimer = 0;
  /** the narrator's Gradium clips; with none, the voice button reads the lines with the browser's speech instead */
  private readonly voice: NarratorVoice;
  /** when the current narrator line's clip ends (performance.now() ms; its length counts with the sound off too) */
  private lineEnd = 0;

  constructor(model: EpisodeModel) {
    this.M = model;
    this.voice = new NarratorVoice(model.clips);
    if (this.voice.has) this.voice.preload();
    this.ui = { t: model.DAY.start, playing: false, view: 'map', active: 'map', photo: null, subtitle: { who: 'Narrator', text: '', seq: 0 },
      fade: false, voice: this.voice.has, hover: null, toast: null, ceremony: false, card: null, share: null };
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
    this.token++; this.cerTok++;
    if (this.cerNext) this.cerNext();
    clearInterval(this.recTimer);
    this.recorder?.cancel(); this.recorder = null;
    clearTimeout(this.syncTimer);
    if ('speechSynthesis' in window) speechSynthesis.cancel();
    this.voice.stop();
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

  /** The narrator line under the stage; read out when the voice is on: its Gradium clip, or (an episode without clips)
   *  the browser's speech. A narrator line's clip sets how long the walkthrough stays on it (lineMs). */
  setSubtitle(who: string, text: string): void {
    this.set({ subtitle: { who, text, seq: this.ui.subtitle.seq + 1 } });
    if (who === 'Narrator') this.lineEnd = performance.now() + (this.voice.clip(text)?.seconds ?? 0) * 1000;
    if (this.voice.has) {
      if (this.ui.voice && who === 'Narrator') void this.voice.play(text); else this.voice.stop();
    } else if (this.ui.voice && 'speechSynthesis' in window && who === 'Narrator') {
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
    if (!voice) this.voice.stop();
  }

  /** What is left of the current narrator line's clip, ms (0 without one). */
  private lineMs(): number { return Math.max(0, this.lineEnd - performance.now()); }

  setHover(h: PlayerUi['hover']): void { if (h || this.ui.hover) this.set({ hover: h }); }

  /* ------------------------------------------------------------ views */
  /** Leaving the ceremony's stage for the day (timeline, previous, map, Escape): stop its beats, and when paused show
   *  the explore line instead of the ceremony's last line. */
  private leaveCeremony(): void {
    if (this.ui.ceremony) this.closeCeremony(true);
    if (this.ui.active === 'ceremony' && !this.ui.playing) this.setSubtitle('Paused', EXPLORE_LINE);
  }

  private async fadeSwap(fn: () => void) {
    this.set({ fade: true }); await sleep(reduceMotion() ? 0 : 420);
    if (this.disposed) return;
    fn(); await sleep(60); this.set({ fade: false });
  }

  showMap(instant?: boolean): Promise<void> {
    this.leaveCeremony();
    this.set({ view: 'map' }); this.closePhoto();
    if (instant) { this.E.mapInstant(); this.set({ active: 'map' }); return Promise.resolve(); }
    // from a place: its scene cross-fades into the map close above it, and the camera rises to the whole day
    if (this.E.active !== 'map' && this.E.active !== 'ceremony') { this.set({ active: 'map' }); return this.E.leaveToMap(); }
    return new Promise((res) => { void this.fadeSwap(() => { this.set({ active: 'map' }); this.E.mapFly().then(res); }); });
  }

  /** The walkthrough leaves a place for the trip at time t: the map close above the place, where the trip starts. */
  private leaveToTrip(t: number): Promise<void> {
    this.leaveCeremony();
    this.set({ view: 'map', active: 'map' }); this.closePhoto();
    return this.E.leaveToMap(t);
  }

  async enterPlace(id: string, quick?: boolean): Promise<void> {
    if (this.ui.view === id) return;
    this.closePhoto(); this.setFollow(false);
    this.leaveCeremony();
    if (this.E.active === 'map' && !quick) {
      // map is map, diorama is diorama: dive down to the place's real spot, then cross-fade into its
      // scene, straight from the dive. The place is ready long before (PlayerEngine.preparePlace); waits only if not.
      await Promise.all([this.E.flyToPlace(id), this.E.placeReady(id)]);
      if (this.disposed) return;
      this.set({ view: id, active: id });
      await this.E.enterFromMap(id);
      return;
    }
    this.set({ view: id });
    await new Promise<void>((res) => { void this.fadeSwap(() => { this.set({ active: id }); this.E.placeFly(id, !!quick).then(res); }); });
  }

  openPhoto(pole: PPole, k: number): void {
    const ph = pole.photos[k];
    this.set({ photo: { pole, k } });
    this.engine?.highlightPole(ph.way ? null : pole);
    this.engine?.popWayPhoto(ph.way ? ph.id : null);
    if (!this.ui.playing) { if (ph.way) this.setSubtitle(this.photoBy(ph), ph.caption || ''); else this.setSubtitle('Narrator', ph.line); }
  }

  closePhoto(): void {
    if (this.ui.photo) this.set({ photo: null });
    this.engine?.highlightPole(null);
    this.engine?.popWayPhoto(null);
  }

  /** The subtitle's label for a photo taken on the way, which has its caption instead of a narrator line. */
  private photoBy(ph: PPhoto) { return 'Photo by ' + (this.M.P[ph.by]?.name ?? ph.by); }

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
    if (first) this.pause();
    this.setTime(t); this.syncViewToTime();
  }

  clickPole(pole: PPole): void { this.pause(); this.setTime(pole.photos[0].time); this.openPhoto(pole, 0); }

  /** A photo taken on the way (its pin on the map, or its dot on the timeline): the group where the route passes it,
   *  the camera down to it, and the photo in the panel with the trip's other photos. */
  clickWayPhoto(ph: PPhoto): void {
    if (!ph.way) return;
    this.pause(); clearTimeout(this.syncTimer); this.setTime(ph.way.t);
    const open = () => { if (this.disposed) return; this.openPhoto(ph.pole, ph.k); void this.E.flyToRoute(ph.way!.t); };
    if (this.ui.view !== 'map') void this.showMap().then(open); else open();
  }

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
    this.pause();
    const ph = p.pole.photos[k]; if (ph.way) this.setTime(ph.way.t);   // a trip's photos: the group moves along with them
    this.openPhoto(p.pole, k);
  }

  togglePlay(): void { if (this.ui.playing) this.pause(); else void this.play(); }

  nextChapter(): void {
    this.pause();
    const nx = this.M.places.find((pl) => pl.from > this.ui.t + 1);
    if (nx) { this.setTime(nx.from + 5); void this.enterPlace(nx.id); } else { this.setTime(this.M.DAY.end); void this.openCeremony(false); }
  }

  prevChapter(): void {
    this.pause();
    const P = this.M.places, cur = placeAt(this.M, this.ui.t);
    const idx = cur ? P.indexOf(cur) - 1 : P.filter((pl) => pl.to < this.ui.t).length - 1;
    if (idx >= 0) { this.setTime(P[idx].from + 5); void this.enterPlace(P[idx].id); } else { this.setTime(this.M.DAY.start); void this.showMap(); }
  }

  /** The ceremony's block on the timeline, after the day's end: the end of the day and the award ceremony, playing on
   *  its own, the same as when the walkthrough reaches the end. Already running: nothing (a finished one starts again). */
  goToCeremony(): void {
    if (this.ui.ceremony) return;
    this.pause(); clearTimeout(this.syncTimer);   // a scrub just before must not take the stage back to the day
    this.setTime(this.M.DAY.end); void this.openCeremony(true);
  }

  /** Escape: close the share screen, else stop the ceremony (back to the map), else close the photo. */
  escape(): void {
    if (this.ui.share) this.closeShare();
    else if (this.ui.ceremony) this.closeCeremony(false);
    else if (this.ui.photo) this.closePhoto();
  }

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
    const { DAY, places: PLACES, travels: TRAVELS, ep } = this.M;
    this.setPlaying(true); const tok = ++this.token;
    if (this.ui.t >= DAY.end - 1) { this.setTime(DAY.start); if (this.ui.view !== 'map') await this.showMap(); }
    try {
      if (this.ui.t < PLACES[0].from) {
        if (this.ui.view !== 'map') await this.showMap();
        this.setSubtitle('Narrator', ep.cold_open.text);
        if (!await this.animateTime(PLACES[0].from, Math.max(RULES.coldOpenMs, this.lineMs()), tok)) return;
      }
      for (let pi = 0; pi < PLACES.length; pi++) {
        const pl = PLACES[pi];
        if (this.ui.t <= pl.to && this.ui.t >= pl.from - 10) {
          if (this.ui.view !== pl.id) {
            this.setSubtitle('Narrator', pl.intro.text); await this.enterPlace(pl.id); if (tok !== this.token) return;
            if (!await this.wait(this.lineMs(), tok)) return;   // the intro's clip plays to its end
          }
          for (const po of pl.poles) {
            for (let k = 0; k < po.photos.length; k++) {
              const ph = po.photos[k]; if (ph.time < this.ui.t - 1) continue;
              const fly = this.E.flyToPhoto(ph); const tm = this.animateTime(ph.time, RULES.photoClockMs, tok);
              await Promise.all([fly, tm]); if (tok !== this.token) return;
              this.openPhoto(po, k); this.setSubtitle('Narrator', ph.line);
              if (!await this.wait(Math.max(RULES.photoMinMs, ph.seconds * 1000), tok)) return;   // the line's length: its clip's, else estimated
            }
          }
          this.closePhoto();
        }
        if (pi < PLACES.length - 1 && this.ui.t < TRAVELS[pi].to) {
          if (!await this.travelTour(tok, pi)) return;
        }
      }
      await this.showMap(); if (tok !== this.token) return;
      this.setSubtitle('Narrator', ep.closing.text);
      if (!await this.animateTime(DAY.end, Math.max(RULES.closingMs, this.lineMs()), tok)) return;
      this.setPlaying(false);
      void this.openCeremony(true);
    } finally {
      if (tok === this.token && this.engine) { this.setPlaying(false); this.setFollow(false); this.engine.setControlsEnabled(true); }
    }
  }

  // Google-Earth-style trip: the camera follows the group along the real route. It flies over the photos taken on the
  // way without stopping (their pins pop as the group passes). From a place, the place fades into the
  // map close above it and the camera rises only to the trip's view, not to the whole day; from the
  // map (play after a pause), the camera flies down to it.
  private async travelTour(tok: number, gi: number): Promise<boolean> {
    const G = this.M.travels[gi], t0 = Math.max(this.ui.t, G.from + 0.5);
    if (this.ui.view !== 'map') await this.leaveToTrip(t0); else await this.E.flyToRoute(t0, true);
    if (tok !== this.token) return false;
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
    this.setSubtitle('Paused', EXPLORE_LINE);
    if ('speechSynthesis' in window) speechSynthesis.cancel();
    this.voice.stop();
  }

  /* ------------------------------------------------------------ award ceremony */
  private setCard(card: AwardCard | null) { this.set({ card }); }

  private async cwait(ms: number, tok: number): Promise<boolean> {
    const end = performance.now() + ms;
    while (performance.now() < end) { if (tok !== this.cerTok) return false; await sleep(50); }
    return tok === this.cerTok;
  }

  /** Waits for "Next", or ms when playing on its own (0: only "Next"); false when the ceremony was stopped. */
  private waitNext(ms: number, tok: number): Promise<boolean> {
    return new Promise((res) => {
      let done = false;
      const fin = (v: boolean) => { if (done) return; done = true; this.cerNext = null; clearInterval(iv); clearTimeout(to); res(v); };
      this.cerNext = () => fin(true);
      const iv = window.setInterval(() => { if (tok !== this.cerTok) fin(false); }, 100);
      const to = ms ? window.setTimeout(() => fin(tok === this.cerTok), ms) : 0;
    });
  }

  /** The award ceremony: each award (tease, drumroll, spotlight, star, confetti, card), then the star of the day (the
   *  only one with two awards) steps out, rises on a pedestal and cheers, then the share screen. No podium: almost
   *  everyone gets a star. auto: it plays on its own (from play), else it waits for "Next". */
  async openCeremony(auto: boolean): Promise<void> {
    if (!this.engine || this.disposed) return;
    this.pause(); this.closePhoto(); this.setFollow(false);
    const E = this.engine, M = this.M, C = E.ensureCeremony();
    await new Promise<void>((r) => { void this.fadeSwap(() => { this.set({ view: 'ceremony', active: 'ceremony' }); E.setActive('ceremony'); E.resetCeremony(); r(); }); });
    if (this.disposed) return;
    const tok = ++this.cerTok; this.cerStep = 0;
    this.set({ ceremony: true }); this.setCard(null);
    const sound = () => this.ui.voice;
    this.setSubtitle('Narrator', M.cerIntro || 'Everybody on stage, please. It is time for the awards.');
    if (!await this.cwait(Math.max(RULES.cerOpenMs, this.lineMs()), tok)) return;
    for (let i = 0; i < M.ceremony.length; i++) {
      const a = M.ceremony[i], p = M.P[a.who];
      this.setCard(null); C.tease();
      this.setSubtitle('Narrator', a.tease);
      // with a clip: the tease is read first, then a short drumroll (over the voice it would drown it out)
      const read = this.lineMs(); if (read && !await this.cwait(read, tok)) return;
      sfxDrumroll(sound(), read ? 1.6 : 2.6);
      if (!await this.cwait(reduceMotion() ? 600 : read ? 1600 : RULES.cerTeaseMs, tok)) return;
      C.reveal(a.who);
      if (!await this.cwait(RULES.cerRevealMs, tok)) return;
      this.setSubtitle('Narrator', (p?.name ?? a.who) + '!'); sfxFanfare(sound(), false);
      C.flyStar(a.who);
      if (!await this.cwait(RULES.cerStarMs, tok)) return;
      C.award(a.who);
      this.setCard({ kind: a.kind, btn: i < M.ceremony.length - 1 ? 'Next award' : M.star ? 'Star of the day' : 'See the episode', title: p?.name ?? a.who, color: p?.color ?? '#f2c94c', why: a.why,
        photo: a.photo, alt: 'Proof photo: ' + (p?.name ?? a.who) });
      this.setSubtitle('Narrator', a.line);
      this.cerStep = i + 1;
      if (!await this.waitNext(auto ? Math.max(RULES.cerAwardMs, this.lineMs() + 800) : 0, tok)) return;
    }
    // the star of the day: steps out of the line, rises on the pedestal, cheers; the others stay in line and clap
    const S = M.star;
    if (S) {
      const p = M.P[S.who], name = p?.name ?? S.who;
      this.setCard(null); C.tease();
      this.setSubtitle('Narrator', 'And the star of the day is…'); sfxDrumroll(sound(), 1.8);
      if (!await this.cwait(RULES.cerStarIntroMs, tok)) return;
      C.stepOut(S.who); this.setSubtitle('Narrator', name + '!');
      if (!await this.cwait(RULES.cerJumpMs, tok)) return;
      C.crown(S.who); sfxFanfare(sound(), true);
      this.setSubtitle('Narrator', M.cerOutro || name + ', star of the day!');
      if (!await this.cwait(Math.max(RULES.cerWinnerMs, this.lineMs()), tok)) return;
      const n = S.awards.length;
      const rows = M.people.map((q) => ({ who: q.id, name: q.name, color: q.color, star: q.id === S.who,
        awards: M.ceremony.filter((a) => a.who === q.id).map((a) => a.kind) })).filter((r) => r.awards.length);
      this.setCard({ kind: 'Star of the day', btn: 'See the episode', title: name, color: p?.color ?? '#f2c94c',
        why: (n === 2 ? 'The only one with two stars: ' : n > 1 ? `The only one with ${n} stars: ` : '') + S.awards.join(' and ') + '.', rows });
      this.cerStep = M.ceremony.length + 1;
      if (!await this.waitNext(auto ? RULES.cerFinalMs : 0, tok)) return;
    } else if (M.cerOutro) {
      this.setCard(null); this.setSubtitle('Narrator', M.cerOutro);
      if (!await this.cwait(Math.max(RULES.cerWinnerMs, this.lineMs()), tok)) return;
    }
    this.closeCeremony(true); this.openShare();
  }

  /** Stops the ceremony's beats; silent: stay on the stage, else back to the map. */
  closeCeremony(silent: boolean): void {
    this.cerTok++; this.set({ ceremony: false }); this.setCard(null);
    if (this.cerNext) this.cerNext();
    if (!silent) void this.showMap();
  }

  /** The card's main button. */
  cerNextClick(): void { if (this.cerNext) this.cerNext(); }

  /** "Skip to the episode" on the card. */
  cerSkip(): void { this.closeCeremony(true); this.openShare(); }

  /* ------------------------------------------------------------ share */
  openShare(): void {
    if (this.recorder) { void this.finishRecording(); return; }
    const M = this.M, last = M.ceremony[M.ceremony.length - 1];
    this.set({ share: { photo: (last && last.photo) || M.allPhotos[0]?.url || '', note: SHARE_NOTE, bar: null, busy: false } });
  }

  private patchShare(patch: Partial<ShareUi>) { if (this.ui.share) this.set({ share: { ...this.ui.share, ...patch } }); }

  /** "Explore the day" (and Escape): close the overlay; a recording under way stops without saving. */
  closeShare(): void {
    if (this.recorder) { this.stopRecording(); this.pause(); this.closeCeremony(true); }
    this.set({ share: null });
  }

  /** "Watch again": back to the start of the day, the map, and play. */
  watchAgain(): void {
    this.set({ share: null });
    this.setTime(this.M.DAY.start); void this.showMap().then(() => this.play());
  }

  /** "Save as video": plays the whole episode from the start (ceremony included) and records the stage meanwhile,
   *  then downloads it as <day>.webm. The overlay stays up with a progress bar. */
  async saveVideo(): Promise<void> {
    if (!this.engine || this.recorder || !this.ui.share) return;
    if (!canRecord()) { this.patchShare({ note: "This browser can't record video. Try a recent Chrome, Edge or Firefox." }); return; }
    let rec: EpisodeRecorder;
    // with the narrator's clips the video gets the sound: the voice on, and the player's audio output recorded
    const sound = this.voice.has ? recordTap() : null;
    if (sound && !this.ui.voice) this.set({ voice: true });
    try { rec = new EpisodeRecorder(this.engine, () => this.ui.subtitle, sound); } catch {
      this.patchShare({ note: "Couldn't start the recording in this browser." }); return;
    }
    this.recorder = rec;
    this.patchShare({ busy: true, bar: 0, note: 'Recording the episode… 0%' });
    this.pause(); if (this.ui.ceremony) this.closeCeremony(true);
    this.setTime(this.M.DAY.start); await this.showMap();
    if (this.recorder !== rec) return;
    rec.start();
    const { DAY } = this.M, n = this.M.ceremony.length + 2;
    this.recTimer = window.setInterval(() => {
      const f = this.ui.active === 'ceremony' ? 0.85 + 0.15 * this.cerStep / n : 0.85 * (this.ui.t - DAY.start) / (DAY.end - DAY.start);
      const pct = Math.round(clamp(f, 0, 0.99) * 100);
      this.patchShare({ bar: pct, note: 'Recording the episode… ' + pct + '%' });
    }, 250);
    void this.play();
  }

  private stopRecording(): void {
    clearInterval(this.recTimer);
    this.recorder?.cancel(); this.recorder = null;
  }

  private async finishRecording(): Promise<void> {
    const rec = this.recorder; if (!rec) return;
    this.recorder = null; clearInterval(this.recTimer);
    const secs = rec.seconds, blob = await rec.stop();
    if (this.disposed) return;
    const file = slugify(this.M.dayName) + '.' + rec.ext;
    const url = URL.createObjectURL(blob), a = document.createElement('a');
    a.href = url; a.download = file; document.body.appendChild(a); a.click(); a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    const len = Math.floor(secs / 60) + ':' + String(Math.round(secs % 60)).padStart(2, '0');
    this.patchShare({ bar: 100, busy: false, note: 'Done: ' + file + ' · ' + len + ' · ' + (blob.size / 1e6).toFixed(1) + ' MB.'
      + (rec.hasSound ? ' With the narrator\'s voice.' : ' The narrator\'s lines are in the picture; sound isn\'t recorded.') });
  }
}
