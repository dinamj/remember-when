// Colour modes for the scene kit (sceneKit.ts).
//
// PALETTES: colour modes. Natural maps each material key (see MAT in sceneKit.ts) to a master-palette
//   colour by name. Clay is empty: every material keeps its colourless default.
// paletteHex(name): looks up one master-palette colour by name. sceneKit.ts uses it for colours that
//   come from the layout (people's clothes, lounge chairs, the stage carpet).
import { MASTER_PALETTE, isPaletteColor, type PaletteColor } from './palette.ts';

// Natural mode: default colour of each prop material -> palette colour name.
export const NATURAL: Record<string, PaletteColor> = {
  base: 'taupe', floor: 'silver', floorSide: 'stone', floorSideOutdoor: 'wood', block: 'stone',
  lectern: 'paper', screenFrame: 'charcoal', screenStand: 'graphite',
  slideBg: 'plum', slideAccent: 'magenta', slideInk: 'paper',
  speaker: 'charcoal', speakerGrille: 'graphite',
  sofa: 'denim', sofaLegs: 'graphite',
  loungeSeat: 'blue', chrome: 'stone',
  chairShell: 'paper', chairLegs: 'stone',
  tableTop: 'paper', tableLegs: 'stone',
  laptop: 'stone', laptopScreen: 'charcoal',
  pot: 'charcoal', plantLeaf: 'green', plantStem: 'pine',
  signPole: 'stone', signPanel: 'paper',
  snack: 'honey', drink: 'orange',
  ring: 'violet', stem: 'violet', markerRim: 'violet', photo: 'paper',
  // generic scene: ground, edges, outdoor and shop props
  water: 'sky', street: 'graphite', pavement: 'silver', curb: 'stone',
  wood: 'wood', woodDark: 'bark', metalDark: 'graphite',
  bistro: 'blue', glass: 'paper', counter: 'wood', bread: 'bark', pastry: 'honey',
  grillMetal: 'red', grillDark: 'charcoal', fabric: 'blue', cooler: 'azure', blanket: 'teal',
  parasol: 'coral', bikeFrame: 'red', tire: 'charcoal',
  trunk: 'bark', treeRound: 'leaf', treeConifer: 'pine', bush: 'leaf', rock: 'stone', reeds: 'leaf',
  boatHull: 'paper', tent: 'green', net: 'paper', ball: 'orange', board: 'charcoal', bin: 'green',
  bulb: 'yellow', ember: 'charcoal',
};

/** Hex value of a master-palette colour; throws on unknown names (layouts name colours as free strings). */
export function paletteHex(name: string): number {
  if (!isPaletteColor(name)) throw new Error('Unknown palette colour: ' + name);
  return MASTER_PALETTE[name];
}

export type PaletteMode = 'clay' | 'natural';

/** Material key -> hex, per colour mode. A key missing from a mode keeps the material's Clay colour. */
export type Palette = Record<string, number>;

export const PALETTES: Record<PaletteMode, Palette> = {
  clay: {},
  natural: Object.fromEntries(Object.entries(NATURAL).map(([key, name]) => [key, paletteHex(name)])),
};

export const PALETTE_MODES = Object.keys(PALETTES) as PaletteMode[];

export const isPaletteMode = (mode: string): mode is PaletteMode => mode in PALETTES;
