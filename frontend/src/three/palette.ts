// Our master palette, shared by all scenes. Every colour a scene may use, with general names.
// Values come from the hand-tuned Natural look of the barbecue scene (real-life hues, medium saturation),
// with near-duplicates merged and a few colours added for variety (marked "new").
// To add a colour: give it a general name (not per object) and note a typical use.
export const MASTER_PALETTE = {
  // neutrals
  paper:    0xf2efe8,  // plates, lids, photo frames
  stone:    0xb8b2a8,  // rocks, metal bowls
  graphite: 0x55565a,  // frames, poles, handles
  charcoal: 0x3a3a3d,  // grill grate, cords
  silver:   0xd3d1cc,  // concrete floors, light grey surfaces (new)
  // greens
  grass:    0xb9d39a,  // lawn
  leaf:     0x7bb563,  // round trees, bushes, reeds
  green:    0x4f9e62,  // clothes, chairs, bottles
  pine:     0x3d7a52,  // conifers, dark foliage
  // blues and teal
  sky:      0x79aed6,  // water surface
  azure:    0x3f93cf,  // cooler, bright plastic
  blue:     0x4469c4,  // clothes, chairs
  denim:    0x4a5f82,  // jeans, deep water
  teal:     0x4aa39a,  // blankets, towels
  // warm colours
  red:      0xc0483f,  // grill, red objects
  coral:    0xd9606a,  // clothes
  orange:   0xec8a3a,  // frisbee, chairs, drinks
  honey:    0xdca866,  // bread, light food
  yellow:   0xe9bd45,  // clothes
  plum:     0x8e6bb8,  // clothes (new)
  magenta:  0xc94b92,  // stage carpet, bold pink fabric (new)
  // earth
  sand:     0xd9c08e,  // paths, light trousers
  wood:     0xc9a06c,  // tables, soil edge, khaki
  taupe:    0xb89f86,  // plinth, paper bags
  bark:     0x8f6a4e,  // tree trunks, grilled food
  // skin tones
  skin1:    0xf0cfb2,
  skin2:    0xe2b796,
  skin3:    0xc99572,
  skin4:    0x8a5a3e,  // (new)
  // app UI only (photo markers); no real object uses it
  violet:   0x7a5ce6,
} as const satisfies Record<string, number>;

/** A colour name of the master palette. */
export type PaletteColor = keyof typeof MASTER_PALETTE;

export const isPaletteColor = (name: string): name is PaletteColor => name in MASTER_PALETTE;
