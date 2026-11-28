// People colours: the colour each person picks for their profile. Separate from the master palette:
// brighter and more contrasty, because they mark people in the UI, not objects in the scene.
// Used for the avatar circle, the map pin, the dots on photo chips, names on award cards, and the frame of a photo
// pole in the 3D scene (colour of whoever took most of that pole's photos). Never for clothes or skin.
// No purples: violet stays the photo markers' colour when nobody is known.
// ink: the text colour that reads on it (initials in the avatar).
export interface PeopleColorSpec {
  hex: number;
  ink: number;
}

export const PEOPLE_PALETTE = {
  tomato:    { hex: 0xf0493e, ink: 0xffffff },
  tangerine: { hex: 0xff8a1f, ink: 0x23252a },
  sunflower: { hex: 0xffc928, ink: 0x23252a },
  lime:      { hex: 0x9ad62a, ink: 0x23252a },
  emerald:   { hex: 0x14b26a, ink: 0xffffff },
  pine:      { hex: 0x0f8a7a, ink: 0xffffff },
  aqua:      { hex: 0x19c3d6, ink: 0x23252a },
  cobalt:    { hex: 0x2b6cf0, ink: 0xffffff },
  fuchsia:   { hex: 0xe83e9c, ink: 0xffffff },
  rose:      { hex: 0xff7a9a, ink: 0x23252a },
  cocoa:     { hex: 0x8a5a3c, ink: 0xffffff },
  slate:     { hex: 0x4a5568, ink: 0xffffff },
} as const satisfies Record<string, PeopleColorSpec>;

/** A people colour name. */
export type PeopleColor = keyof typeof PEOPLE_PALETTE;

export const isPeopleColor = (name: string): name is PeopleColor => name in PEOPLE_PALETTE;
