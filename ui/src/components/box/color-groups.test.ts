import { describe, expect, it } from 'vitest'
import { COLOR_GROUPS, colorGroup, groupHex } from './color-groups'
import { FILAMENT_PALETTE } from './filament-palette'

describe('color groups', () => {
  it('puts every palette color where its name says', () => {
    const groups: Record<string, string[]> = {}
    for (const { hex, key } of FILAMENT_PALETTE) (groups[colorGroup(hex)!] ??= []).push(key)
    expect(groups).toEqual({
      red: ['burgundy', 'red', 'coral'],
      orange: ['orange'],
      brown: ['copper', 'brown', 'beige', 'tan', 'dark_brown'],
      yellow: ['gold', 'yellow', 'pastel_yellow'],
      green: ['lime', 'olive', 'neon_green', 'green', 'teal', 'pastel_green', 'mint'],
      blue: ['petrol', 'sky_blue', 'blue', 'navy', 'baby_blue'],
      purple: ['violet', 'purple', 'lavender'],
      pink: ['magenta', 'pink', 'rose', 'pastel_pink'],
      white: ['white'],
      gray: ['light_gray', 'gray', 'charcoal'],
      black: ['black'],
    })
  })

  it('shows each group with a color of its own', () => {
    expect(COLOR_GROUPS.map((group) => colorGroup(groupHex(group)))).toEqual([...COLOR_GROUPS])
  })

  it('reads the pure colors, off-whites, and near-blacks spools have', () => {
    const of = (...hexes: string[]) => hexes.map(colorGroup)
    expect(of('#FF0000', '#FFFF00', '#00ff00', '00FFFF', '#0000FF', '#FF00FF', '#800080')).toEqual(['red', 'yellow', 'green', 'blue', 'blue', 'pink', 'purple'])
    expect(of('#1D1D1F', '#26262B', '#F2EFE8', '#C8CCD2')).toEqual(['black', 'black', 'white', 'gray'])
    expect(colorGroup('none')).toBeNull()
  })
})
