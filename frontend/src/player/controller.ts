// The player's state and the walkthrough: the playhead, play and pause, the narrator line, the open photo, and the
// lean-back tour through the day (cold open, each place and its photos, the trips, the closing line), then the award
// ceremony and the share screen.
// click handlers of the player), with the same order, timings (PLAYER_RULES) and cancel tokens. It drives the three.js
// engine and publishes a snapshot that the React components render (subscribe / getSnapshot, for useSyncExternalStore).
import type { EpisodeModel, PPhoto, PPlace, PPole } from './episode.ts';
import { placeAt } from './episode.ts';
import type { PlayerEngine } from './engine/PlayerEngine.ts';
import { RULES, tripMs } from './rules.ts';
import { audioOut, setMuted, playSfx, preloadSfx, stopSfx } from './sfx.ts';
import { NarratorVoice } from './voice.ts';
import { clamp, ease, fmt, lerp, reduceMotion, sleep } from './util.ts';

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
  /** the running ceremony plays on its own (Play); paused, it holds and waits at each card for Next */
  cerPlaying: boolean;
  card: AwardCard | null;
  share: ShareUi | null;
}

export const SHARE_NOTE = 'Everyone in this day gets the same episode.';
/** The paused line, the player's one how-to (the hint chip went; photo markers have each person's colour,
 *  so no colour named). */
const EXPLORE_LINE = 'Explore on your own: drag the timeline, click a place or a photo marker. Press play to continue.';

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
  /** the ceremony's step: 0 the opening line, 1..n the awards, n + 1 the star of the day (or the outro) */
  private cerAt = 0;
  /** paused by the user: the ceremony's beats hold where they are (until Play, or Next moves on to the next card) */
  private cerHold = false;
  /** Play: the narrator's first line waits until then (performance.now() ms), so the voice doesn't start the moment
   *  Play is pressed (RULES.playLeadMs) */
  private leadEnd = 0;
  /** Previous / Next on the map: the time they move the group to (an arrival, the day's start) while on the way */
  private navT: number | null = null;
  /** a departure stop (Previous / Next): Play there follows the way on instead of going back into the place */
  private leftAt: { id: string; t: number } | null = null;
  /** the narrator's Gradium clips; with none, the voice button reads the lines with the browser's speech instead */
  private readonly voice: NarratorVoice;
  /** when the current narrator line's clip ends (performance.now() ms; its length counts with the sound off too) */
  private lineEnd = 0;

  constructor(model: EpisodeModel) {
    this.M = model;
    this.voice = new NarratorVoice(model.clips);
    if (this.voice.has) this.voice.preload();
    if (model.ceremony.length) preloadSfx();
    this.ui = { t: model.DAY.start, playing: false, view: 'map', active: 'map', photo: null, subtitle: { who: 'Narrator', text: '', seq: 0 },
      fade: false, voice: this.voice.has, hover: null, toast: null, ceremony: false, cerPlaying: false, card: null, share: null };
    setMuted(!this.ui.voice);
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
      if (who === 'Narrator') void this.voice.play(text); else this.voice.stop();   // muted: it plays on, silent
    } else if (this.ui.voice && 'speechSynthesis' in window && who === 'Narrator') {
      try {
        speechSynthesis.cancel(); const u = new SpeechSynthesisUtterance(text.replace(/[“”]/g, '')); u.rate = 0.95; u.pitch = 0.85;
        const v = speechSynthesis.getVoices().find((x) => /en-GB/.test(x.lang)) || speechSynthesis.getVoices().find((x) => /^en/.test(x.lang)); if (v) u.voice = v;
        speechSynthesis.speak(u);
      } catch { /* no voice */ }
    }
  }

  toast(text: string): void { this.set({ toast: { text, seq: (this.ui.toast?.seq ?? 0) + 1 } }); }

  /** The sound button: mutes and unmutes the whole player at once. The clips and the ceremony's
   *  sounds keep playing in time, silent, so unmuting is heard mid-line. (The browser's speech, for an episode without
   *  clips, can't be silenced: muting stops it, and it reads again from the next line.) */
  toggleVoice(): void {
    const voice = !this.ui.voice; this.set({ voice });
    setMuted(!voice); this.voice.mute(!voice);
    if (!voice && 'speechSynthesis' in window) speechSynthesis.cancel();
  }

  /** What is left of the current narrator line's clip, ms (0 without one). */
  private lineMs(): number { return Math.max(0, this.lineEnd - performance.now()); }

  /** What is left of the current line's speech, ms: its clip without the silence at its end (RULES.clipTailMs). For the
   *  short beats (a trip, a name called out), which go on while that silence plays. */
  private speechMs(): number { return Math.max(0, this.lineMs() - RULES.clipTailMs); }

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

  /** Play / pause; on the ceremony's stage, the ceremony's. */
  togglePlay(): void {
    if (this.ui.active === 'ceremony') this.toggleCeremony();
    else if (this.ui.playing) this.pause(); else void this.play();
  }

  /** Next: on the map, to the moment the group has arrived at the next place (Play then dives into it); after the
   *  last place, the award ceremony. In the ceremony: the next award, at the end the share screen. */
  /** Previous / Next's stops: each place's arrival and its departure (the start of the way on), in the day's order. */
  private get stops(): { t: number; pl: PPlace; leave: boolean }[] {
    return this.M.places.flatMap((pl) => [{ t: pl.from, pl, leave: false }, { t: pl.to, pl, leave: true }]);
  }

  /** Next: on the map, to the next stop: a place's arrival (Play then dives into it) or its departure
   *  (Play follows the way on); after the last place's departure, the award ceremony. In the ceremony: the next award,
   *  at the end the share screen. */
  nextChapter(): void {
    if (this.ui.active === 'ceremony' && this.navT === null) { this.cerStep(1); return; }
    const t = this.navT ?? this.ui.t, nx = this.stops.find((s) => s.t > t + 0.5);
    if (nx) void this.goToStop(nx.pl, nx.leave); else { this.navT = null; this.goToCeremony(); }
  }

  /** Previous: on the map, to the stop before (an arrival or a departure); before the first arrival, the start of the
   *  day. In the ceremony: the award before, from the first award the last place's departure. */
  prevChapter(): void {
    if (this.ui.active === 'ceremony' && this.navT === null && this.cerStep(-1)) return;
    const t = this.navT ?? this.ui.t, pv = [...this.stops].reverse().find((s) => s.t < t - 0.5);
    if (pv) void this.goToStop(pv.pl, pv.leave); else void this.goToStart();
  }

  /** Previous / Next: the camera stays on the map (it rises out of a place or the ceremony) and moves to close above
   *  place pl while the playhead runs to the group's arrival there (leave: its departure), so the avatars walk to it. */
  private async goToStop(pl: PPlace, leave: boolean): Promise<void> {
    const to = leave ? pl.to : pl.from;
    const tok = await this.navStart(to); if (tok === null) return;
    let fly: Promise<void>, ms: number = RULES.navFlyMs;
    if (this.E.active !== 'map') { ms = RULES.showMapFlyMs; this.set({ view: 'map', active: 'map' }); fly = this.E.leaveToMap(to); }
    else fly = this.E.flyToRoute(to, true, ms);
    await Promise.all([fly, this.animateTime(to, ms, tok)]);
    if (tok !== this.token) return;
    this.navT = null;
    this.leftAt = leave ? { id: pl.id, t: to } : null;
    const last = pl === this.M.places[this.M.places.length - 1];
    this.setSubtitle('Paused', leave ? 'Leaving ' + pl.name + ', ' + fmt(to) + '. Press play to ' + (last ? 'end the day.' : 'go on.')
      : pl.name + ', ' + fmt(to) + '. Press play to go in.');
  }

  /** Previous from the first place: the whole day on the map at its start (Play plays the opening line). */
  private async goToStart(): Promise<void> {
    const to = this.M.DAY.start;
    const tok = await this.navStart(to); if (tok === null) return;
    let fly: Promise<void>, ms: number = RULES.navFlyMs;
    if (this.E.active !== 'map') { ms = RULES.showMapFlyMs; this.set({ view: 'map', active: 'map' }); fly = this.E.leaveToMap(); }
    else fly = this.E.flyHome(ms);
    await Promise.all([fly, this.animateTime(to, ms, tok)]);
    if (tok !== this.token) return;
    this.navT = null;
    this.setSubtitle('Narrator', 'Press play to watch “' + this.M.dayName + '”, or explore it yourself.');
  }

  /** The start of a move by Previous / Next: stops the walkthrough, a pending scrub and the ceremony (its stage fades to
   *  the map's home view). Its token, or null when another move or action came first. */
  private async navStart(to: number): Promise<number | null> {
    this.pause(); clearTimeout(this.syncTimer);
    this.silence();   // the line still sounding (a photo's, the ceremony's) stops with the click, not when the move ends
    const tok = ++this.token; this.navT = to;
    this.closePhoto(); this.setFollow(false);
    if (this.ui.ceremony) this.closeCeremony(true); else this.cerTok++;   // also one still fading in
    if (this.ui.active === 'ceremony') {
      this.set({ share: null });
      await this.fadeSwap(() => { this.set({ view: 'map', active: 'map' }); this.E.mapInstant(); });
      if (tok !== this.token || this.disposed) return null;
    }
    return tok;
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
    this.leadEnd = performance.now() + RULES.playLeadMs;
    const left = this.leftAt; this.leftAt = null;
    audioOut();   // wake the sound now (Play is the user's click), so it's running when the voice starts
    if (this.navT !== null) { this.setTime(this.navT); this.navT = null; }   // Play during a Previous / Next move
    if (this.ui.t >= DAY.end - 1) { this.setTime(DAY.start); if (this.ui.view !== 'map') await this.showMap(); }
    try {
      if (this.ui.t < PLACES[0].from) {
        if (this.ui.view !== 'map') await this.showMap();
        if (!await this.lead(tok)) return;
        this.setSubtitle('Narrator', ep.cold_open.text);
        if (!await this.animateTime(PLACES[0].from, Math.max(RULES.coldOpenMs, this.lineMs()), tok)) return;
      }
      for (let pi = 0; pi < PLACES.length; pi++) {
        const pl = PLACES[pi];
        if (this.ui.t <= pl.to && this.ui.t >= pl.from - 10 && !(left?.id === pl.id && left.t === this.ui.t)) {
          if (this.ui.view !== pl.id) {
            // the dive starts at once; the intro follows the lead in (Play at an arrival: about halfway down)
            const enter = this.enterPlace(pl.id);
            if (!await this.lead(tok)) return;
            this.setSubtitle('Narrator', pl.intro.text); await enter; if (tok !== this.token) return;
            if (!await this.wait(this.lineMs(), tok)) return;   // the intro's clip plays to its end
          }
          for (const po of pl.poles) {
            for (let k = 0; k < po.photos.length; k++) {
              const ph = po.photos[k]; if (ph.time < this.ui.t - 1) continue;
              const fly = this.E.flyToPhoto(ph); const tm = this.animateTime(ph.time, RULES.photoClockMs, tok);
              await Promise.all([fly, tm]); if (tok !== this.token) return;
              if (!await this.lead(tok)) return;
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
      if (!await this.lead(tok)) return false;
      this.setSubtitle('Narrator', this.M.legLines[i]);
      // longer routes take a bit longer; a trip line that speaks longer than the trip stretches it just enough to end
      // during the settle after arriving (the voice mustn't make trips much longer)
      const ms = Math.max(this.M.routes[i].ms ?? tripMs(this.M.routes[i].m), this.speechMs() - RULES.tripSettleMs);
      if (!await this.animateTime(this.M.legT[i][1], ms, tok)) return false;
    }
    if (!await this.animateTime(G.to, RULES.tripSettleMs, tok)) return false;
    this.setFollow(false);
    return true;
  }

  /** Waits for the rest of Play's lead in (nothing once it's over); false when stopped meanwhile. */
  private lead(tok: number): Promise<boolean> { return this.wait(Math.max(0, this.leadEnd - performance.now()), tok); }

  /** Stops whatever is sounding now: the narrator's clip (or the browser's speech) and the ceremony's sounds. */
  private silence(): void {
    this.voice.stop(); stopSfx();
    if ('speechSynthesis' in window) speechSynthesis.cancel();
  }

  pause(): void {
    this.setFollow(false);
    if (this.navT !== null) { this.token++; this.navT = null; }   // a Previous / Next move stops where it is
    if (!this.ui.playing) return;
    this.token++; this.setPlaying(false);
    this.engine?.setControlsEnabled(true, true);
    this.setSubtitle('Paused', EXPLORE_LINE);
    if ('speechSynthesis' in window) speechSynthesis.cancel();
    this.voice.stop();
  }

  /* ------------------------------------------------------------ award ceremony */
  private setCard(card: AwardCard | null) { this.set({ card }); }

  /** Waits ms of the ceremony's beats (they hold while it's paused); false when it was stopped or moved on. */
  private async cwait(ms: number, tok: number): Promise<boolean> {
    let end = performance.now() + ms, last = performance.now();
    while (performance.now() < end) {
      if (tok !== this.cerTok) return false;
      await sleep(50);
      const now = performance.now(); if (this.cerHold) end += now - last; last = now;
    }
    return tok === this.cerTok;
  }

  /** Waits at a card for "Next", or ms while it plays on its own (paused: only "Next" or Play); false when the
   *  ceremony was stopped or moved on. */
  private waitNext(ms: number, tok: number): Promise<boolean> {
    return new Promise((res) => {
      let done = false, left = ms, last = performance.now();
      const fin = (v: boolean) => { if (done) return; done = true; this.cerNext = null; clearInterval(iv); res(v); };
      this.cerNext = () => fin(tok === this.cerTok);
      const iv = window.setInterval(() => {
        if (tok !== this.cerTok) { fin(false); return; }
        const now = performance.now(); if (this.ui.cerPlaying) left -= now - last; last = now;
        if (left <= 0) fin(true);
      }, 100);
    });
  }

  /** The ceremony's steps: the opening line, each award, the star of the day (or the outro). */
  private get cerSteps(): number { return this.M.ceremony.length + 2; }

  /** The award ceremony: each award (tease, build-up, spotlight, the name, star, confetti, card), then the star of the day (the
   *  only one with two awards) steps out, rises on a pedestal and cheers, then the share screen. No podium: almost
   *  everyone gets a star. auto: it plays on its own (Play), else it waits at each card for
   *  "Next". from: the step to start at (Previous / Next), with the stars of the awards before it already given. */
  async openCeremony(auto: boolean, from = 0): Promise<void> {
    if (!this.engine || this.disposed) return;
    this.pause(); this.closePhoto(); this.setFollow(false);
    const E = this.engine, M = this.M, C = E.ensureCeremony();
    const tok = ++this.cerTok, lead = performance.now() + RULES.playLeadMs;   // a ceremony still running stops here
    audioOut();
    if (this.cerNext) this.cerNext();
    if (this.ui.active !== 'ceremony') {
      await new Promise<void>((r) => { void this.fadeSwap(() => { if (tok === this.cerTok) { this.set({ view: 'ceremony', active: 'ceremony' }); E.setActive('ceremony'); E.resetCeremony(); } r(); }); });
      if (this.disposed || tok !== this.cerTok) return;
    } else E.resetCeremony();
    this.silence();   // Previous / Next: the line and sounds of the award before stop at once
    if (this.cerHold) this.holdCeremony(false);   // also while paused: the held line ends
    this.cerAt = from;
    this.set({ ceremony: true, cerPlaying: auto, share: null }); this.setCard(null);
    for (let i = 0; i < Math.min(from - 1, M.ceremony.length); i++) C.award(M.ceremony[i].who, true);
    const sound = () => true;   // muted, they play on silently (setMuted), so unmuting is heard on the beat
    if (from <= 0) {
      if (!await this.cwait(Math.max(0, lead - performance.now()), tok)) return;   // a lead in, as after Play
      this.setSubtitle('Narrator', M.cerIntro || 'Everybody on stage, please. It is time for the awards.');
      if (!await this.cwait(Math.max(RULES.cerOpenMs, this.lineMs()), tok)) return;
    }
    for (let i = Math.max(0, from - 1); i < M.ceremony.length; i++) {
      const a = M.ceremony[i], p = M.P[a.who];
      this.cerAt = i + 1;
      this.setCard(null); C.tease();
      this.setSubtitle('Narrator', a.tease);
      // with a clip: the tease is read first, then the soft build-up (public/sfx/), then the winner's name, called out
      const read = this.speechMs(); if (read && !await this.cwait(read, tok)) return;
      playSfx(sound(), 'buildup');
      if (!await this.cwait(reduceMotion() ? 600 : read ? RULES.cerBuildupMs : RULES.cerTeaseMs, tok)) return;
      C.reveal(a.who);
      if (!await this.cwait(RULES.cerRevealMs, tok)) return;
      this.setSubtitle('Narrator', a.reveal); playSfx(sound(), 'reveal');
      C.flyStar(a.who);
      if (!await this.cwait(Math.max(RULES.cerStarMs, this.speechMs()), tok)) return;
      C.award(a.who);
      this.setCard({ kind: a.kind, btn: i < M.ceremony.length - 1 ? 'Next award' : M.star ? 'Star of the day' : 'See the episode', title: p?.name ?? a.who, color: p?.color ?? '#f2c94c', why: a.why,
        photo: a.photo, alt: 'Proof photo: ' + (p?.name ?? a.who) });
      this.setSubtitle('Narrator', a.line);
      if (!await this.waitNext(Math.max(RULES.cerAwardMs, this.lineMs() + 800), tok)) return;
    }
    this.cerAt = M.ceremony.length + 1;
    // the star of the day: steps out of the line, rises on the pedestal, cheers; the others stay in line and clap
    const S = M.star;
    if (S) {
      const p = M.P[S.who], name = p?.name ?? S.who;
      this.setCard(null); C.tease();
      this.setSubtitle('Narrator', S.intro);
      const read = this.speechMs(); if (read && !await this.cwait(read, tok)) return;
      playSfx(sound(), 'buildup-star');
      if (!await this.cwait(read ? RULES.cerBuildupMs : RULES.cerStarIntroMs, tok)) return;
      C.stepOut(S.who); this.setSubtitle('Narrator', S.reveal);
      if (!await this.cwait(Math.max(RULES.cerJumpMs, this.speechMs()), tok)) return;
      C.crown(S.who); playSfx(sound(), 'reveal-star');
      this.setSubtitle('Narrator', M.cerOutro || name + ', star of the day!');
      if (!await this.cwait(Math.max(RULES.cerWinnerMs, this.lineMs()), tok)) return;
      const n = S.awards.length;
      const rows = M.people.map((q) => ({ who: q.id, name: q.name, color: q.color, star: q.id === S.who,
        awards: M.ceremony.filter((a) => a.who === q.id).map((a) => a.kind) })).filter((r) => r.awards.length);
      this.setCard({ kind: 'Star of the day', btn: 'See the episode', title: name, color: p?.color ?? '#f2c94c',
        why: (n === 2 ? 'The only one with two stars: ' : n > 1 ? `The only one with ${n} stars: ` : '') + S.awards.join(' and ') + '.', rows });
      if (!await this.waitNext(RULES.cerFinalMs, tok)) return;
    } else if (M.cerOutro) {
      this.setCard(null); this.setSubtitle('Narrator', M.cerOutro);
      if (!await this.cwait(Math.max(RULES.cerWinnerMs, this.lineMs()), tok)) return;
    }
    this.closeCeremony(true); this.openShare();
  }

  /** Play / pause on the ceremony's stage. Paused, the beats hold and the voice stops, and a card stays until "Next";
   *  Play goes on from there. A finished ceremony starts again. */
  private toggleCeremony(): void {
    if (!this.ui.ceremony) { void this.openCeremony(true); return; }
    const on = !this.ui.cerPlaying;
    this.set({ cerPlaying: on }); this.holdCeremony(!on);
  }

  /** Holds the ceremony's beats and sound (the narrator mid-line, the build-up, the stage's animations) where they are, or lets them go on. */
  private holdCeremony(held: boolean): void {
    if (this.cerHold === held) return;
    this.cerHold = held; this.voice.hold(held); this.engine?.holdCeremony(held);
    if ('speechSynthesis' in window) { if (held) speechSynthesis.pause(); else speechSynthesis.resume(); }
  }

  /** Previous / Next on the ceremony's stage: the award before / after (it plays or holds at its card, as before); after
   *  the last, the share screen. false: nothing before (Previous leaves for the last place). */
  private cerStep(d: number): boolean {
    if (!this.ui.ceremony) {   // finished, the stage still on: Next opens the share screen again
      if (d > 0) { if (!this.ui.share) this.openShare(); return true; }
      return false;
    }
    const to = this.cerAt + d;
    if (d < 0 && to < 1) return false;
    if (to >= this.cerSteps || (to === this.cerSteps - 1 && !this.M.star && !this.M.cerOutro)) { this.closeCeremony(true); this.openShare(); return true; }
    void this.openCeremony(this.ui.cerPlaying, Math.max(1, to));
    return true;
  }

  /** Stops the ceremony's beats; silent: stay on the stage, else back to the map. */
  closeCeremony(silent: boolean): void {
    this.cerTok++; if (this.cerHold) { this.voice.stop(); this.holdCeremony(false); }
    this.set({ ceremony: false, cerPlaying: false }); this.setCard(null);
    if (this.cerNext) this.cerNext();
    if (!silent) void this.showMap();
  }

  /** The card's main button: on to the next award (paused, it plays up to that award's card). */
  cerNextClick(): void { this.holdCeremony(false); if (this.cerNext) this.cerNext(); }

  /** "Skip to the episode" on the card. */
  cerSkip(): void { this.closeCeremony(true); this.openShare(); }

  /* ------------------------------------------------------------ share */
  openShare(): void {
    const M = this.M, last = M.ceremony[M.ceremony.length - 1];
    this.set({ share: { photo: (last && last.photo) || M.allPhotos[0]?.url || '', note: SHARE_NOTE } });
  }

  /** Escape: close the overlay. */
  closeShare(): void {
    this.set({ share: null });
  }

  /** "Explore the day": close the overlay and leave the ceremony's stage for the map, paused at the end of the day. */
  exploreDay(): void {
    this.closeShare(); this.pause(); void this.showMap();
  }

  /** "Watch again": back to the start of the day, the map, and play. */
  watchAgain(): void {
    this.set({ share: null });
    this.setTime(this.M.DAY.start); void this.showMap().then(() => this.play());
  }
}
