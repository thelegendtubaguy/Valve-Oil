// The everyday color a hex code goes by, for finding filaments by the colors of their spools. The names and swatches are
// the filament palette's.
import { FILAMENT_PALETTE } from './filament-palette'

export const COLOR_GROUPS = ['black', 'gray', 'white', 'red', 'orange', 'yellow', 'green', 'blue', 'purple', 'pink', 'brown'] as const
export type ColorGroup = (typeof COLOR_GROUPS)[number]

/** The swatch a group is shown with. */
export const groupHex = (group: ColorGroup) => FILAMENT_PALETTE.find((c) => c.key === group)!.hex

/** The group of a #RRGGBB color, or null for text that isn't one. */
export function colorGroup(hex: string): ColorGroup | null {
  const digits = /^#?([0-9a-f]{6})/i.exec(hex)?.[1]
  if (!digits) return null
  const [r, g, b] = [0, 2, 4].map((at) => parseInt(digits.slice(at, at + 2), 16) / 255)
  const value = Math.max(r, g, b)
  const chroma = value - Math.min(r, g, b)
  const lightness = value - chroma / 2
  if (value < 0.18) return 'black'
  if (chroma < 0.1) return value < 0.22 ? 'black' : lightness > 0.87 ? 'white' : 'gray'
  const hue = (60 * (value === r ? (g - b) / chroma + 6 : value === g ? (b - r) / chroma + 2 : (r - g) / chroma + 4)) % 360
  const muted = chroma / value < 0.5
  if (hue < 12 || hue >= 345) return muted && lightness > 0.7 ? 'pink' : 'red'
  // Orange and yellow that are dark or washed out are the browns, tan, and beige.
  if (hue < 50 && (value < 0.75 || (muted && value < 0.95))) return 'brown'
  if (hue < 40) return 'orange'
  if (hue < 65) return value < 0.6 ? 'green' : 'yellow'
  if (hue < 178) return 'green'
  if (hue < 250) return 'blue'
  if (hue < 300 || (hue < 320 && value < 0.6)) return 'purple'
  return 'pink'
}
