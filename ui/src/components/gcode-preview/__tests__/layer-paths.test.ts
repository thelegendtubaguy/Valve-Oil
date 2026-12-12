import { describe, expect, it } from 'vitest'
import { MoveFlags, type BuildLayerPathsOptions, type MoveStore } from '../types'
import { buildLayerPaths } from '../gcode-preview'
import { LayerPathBuilder, pieceText } from '../layer-paths'

// A made-up layer: travel, extrusion in two tools, arcs both ways, retractions, and speed and fan changes.
function layer(n: number, seed = 7): MoveStore {
  let s = seed
  const rnd = () => ((s = (s * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff)
  const flags = Uint8Array.from({ length: n }, () => {
    const r = rnd()
    if (r < 0.15) return MoveFlags.Retracting
    if (r < 0.3) return 0
    if (r < 0.4) return MoveFlags.Extruding | MoveFlags.Arc | (rnd() < 0.5 ? MoveFlags.Clockwise : 0)
    return MoveFlags.Extruding
  })
  return {
    x: Float32Array.from({ length: n }, () => 50 + rnd() * 150),
    y: Float32Array.from({ length: n }, () => 50 + rnd() * 150),
    z: new Float32Array(n),
    i: Float32Array.from({ length: n }, () => rnd() * 4 - 2),
    j: Float32Array.from({ length: n }, () => rnd() * 4 - 2),
    tool: Uint8Array.from({ length: n }, (_, k) => (k % 97 < 60 ? 0 : 1)),
    flags,
    role: Uint8Array.from({ length: n }, (_, k) => (k >> 5) % 4),
    speed: Uint16Array.from({ length: n }, () => Math.round(rnd() * 300)),
    fan: Uint8Array.from({ length: n }, () => Math.round(rnd() * 255)),
    filePosition: Uint32Array.from({ length: n }, (_, k) => k * 30),
    length: n,
  }
}

const OPTIONS: BuildLayerPathsOptions[] = [
  { includeTools: true },
  { colorBy: 'role', includeMoves: true, includeRetractions: true, includeTools: true },
  { colorBy: 'speed', speedRange: { min: 0, max: 300 }, includeMoves: true },
  { colorBy: 'fan', fanRange: { min: 0, max: 255 }, includeExtrusions: false, includeMoves: true, includeRetractions: true },
]

describe('LayerPathBuilder, following a print a few moves at a time', () => {
  it("gives exactly buildLayerPaths' paths for the moves taken in, however the updates fall", () => {
    const moves = layer(3000)
    for (const options of OPTIONS)
      for (const start of [0, 17]) {
        const b = new LayerPathBuilder(moves, start, options)
        for (const end of [start, start + 1, start + 40, 900, 901, 1500, 2999, 3500]) {
          b.advance(end)
          expect(b.paths()).toEqual(buildLayerPaths(moves, start, end, options))
        }
      }
  })

  it('hands out each group a piece at a time that joins into the whole text, each later piece starting where the text ended', () => {
    const moves = layer(2000, 3)
    for (const options of OPTIONS) {
      const b = new LayerPathBuilder(moves, 5, options)
      const joined = new Map<string, string>([['moves', b.text('moves')]])
      for (const end of [5, 6, 30, 31, 500, 1200, 1999]) {
        for (const p of b.advance(end)) {
          const before = joined.get(p.key) ?? ''
          if (before) {
            // The piece is drawn as a path of its own, starting at the point the group's text ended.
            expect(p.from).not.toBeNull()
            expect(before.endsWith(p.from!)).toBe(true)
            expect(pieceText(p)).toBe(p.text.startsWith('M') ? p.text : `M${p.from}${p.text}`)
          } else expect(p.from).toBeNull()
          joined.set(p.key, before + p.text)
        }
      }
      const whole = b.paths()
      for (const [key, text] of Object.entries(whole.extrusions)) expect(joined.get(key)).toBe(text)
      if (options.includeMoves) expect(joined.get('moves')).toBe(whole.moves)
    }
  })
})
