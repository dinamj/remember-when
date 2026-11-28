/* Player rules: every timing and limit of the replay in one place, so the app takes them from here instead of
   inventing its own.
   Not set in stone: "decided" values are agreed; "draft" values are starting points we are still tuning.
   Narration line lengths come from the pipeline (pipeline/export.py). */
export const PLAYER_RULES = {
  // trips between places (map)
  tripMinMs: 4000,          // decided: no trip shorter than this
  tripMaxMs: 9000,          // decided: no trip longer than this
  tripBaseMs: 3500,         // decided: length = base + perDoubling * log2(1 + km), then clamped: 1 km about 5 s, 10 km about 8 s
  tripPerDoublingMs: 1300,  // decided
  tripFlyInMs: 2000,        // draft: camera flies down to the start of the route
  tripSettleMs: 900,        // draft: after arriving, before entering the place
  followFarOverM: 4000,     // draft: routes longer than this are followed from higher up
  wayPopMs: 280,            // draft: a photo taken on the way: its map pin pops this long as the group passes it (the trip doesn't stop)
  // places and photos
  enterPlaceFlyMs: 2000,    // draft: camera flies from the map into a place
  showMapFlyMs: 1400,       // draft: back out to the map
  playLeadMs: 1000,         // decided: after Play, the narrator's first line waits this long (it started too suddenly)
  navFlyMs: 1600,           // draft: Previous / Next on the map: the camera and the group move to a place's arrival
  revealFadeMs: 700,        // draft: the map cross-fades into a place's scene at the end of the dive (and back), while both cameras keep moving
  photoFlyMs: 1800,         // draft: camera moves to the next photo pole
  photoClockMs: 1600,       // draft: the clock runs to the photo's time meanwhile
  photoMinMs: 3600,         // draft: a photo stays up at least this long, else as long as its narration line
  poleSlideMs: 3000,        // draft: a pole with several photos shows each this long
  panelSlideMs: 350,        // draft: the photo panel slides in from the right (a sheet up from the bottom on phones) while the stage narrows; closing the same way back
  // day
  coldOpenMs: 3500,         // draft: clock runs from the start of the day to the first place
  closingMs: 2400,          // draft: clock runs to the end of the day before the ceremony
  // award ceremony (fixed beats; they don't follow the narration line lengths yet). Used from step 6 on.
  cerOpenMs: 2800,          // draft: "Everybody on stage, please."
  cerTeaseMs: 2800,         // draft: the tease and the build-up, without a voice clip
  cerBuildupMs: 1400,       // draft: the soft build-up (public/sfx/buildup.mp3) after a voiced tease, before the winner
  clipTailMs: 1000,         // draft: the silence at the end of a voice clip (about 0.85 s) plus voice.py's PAD; short beats (a trip, a name) go on during it
  cerRevealMs: 500,         // draft: spotlight on the winner before the name
  cerStarMs: 1200,          // draft: the star flies in
  cerAwardMs: 5600,         // draft: award card and line, when playing on its own
  cerStarIntroMs: 1800,     // draft: "And the star of the day is..." and the build-up, without a voice clip
  cerJumpMs: 1100,          // draft: the star of the day steps out of the line to the front
  cerPedestalRiseMs: 1300,  // draft: their pedestal rises out of the stage and lifts them (eased, slight overshoot)
  cerWinnerMs: 2600,        // draft: the star of the day cheers before their card shows
  cerFinalMs: 7000,         // draft: the star of the day's card, when playing on its own
} as const;

export const RULES = PLAYER_RULES;   // short name used in the player

const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(b, v));

/** How long the group takes to move along a route on screen: grows with the distance, but slower and slower, within
 *  limits. The time between the places' photos doesn't count: the clock shows that. */
export const tripMs = (m: number) => clamp(RULES.tripBaseMs + RULES.tripPerDoublingMs * Math.log2(1 + m / 1000), RULES.tripMinMs, RULES.tripMaxMs);
