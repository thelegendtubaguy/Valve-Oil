// @vitest-environment happy-dom
import { expect, it } from 'vitest'
import type { RawSpool } from '../../spoolman/spoolman'
import { serverColors } from './spool-colors'

const database = [
  { id: 'QFA01', name: 'QIDI PLA Basic', type: 'PLA', vendor: 'QIDI' },
  { id: 'QFA00', name: 'Generic PLA', type: 'PLA', vendor: 'Generic' },
  { id: 'QFG00', name: 'Generic PETG', type: 'PETG', vendor: 'Generic' },
]
const at = '2026-12-01T00:00:00Z'
const spool = (id: number, last_used: string | undefined, material: string, over: object, archived = false) =>
  ({ id, registered: at, archived, last_used, filament: { id, registered: at, density: 1.24, diameter: 1.75, material, ...over } }) as RawSpool

it("gives each of Spoolman's spools' colors to the filament a slot given it gets, the last used first", () => {
  const vendor = { id: 1, registered: at, name: 'QIDI' }
  const colors = serverColors(
    [
      spool(1, '2026-12-01T00:00:00Z', 'PLA', { vendor, name: 'PLA Basic', color_hex: 'FF0000' }),
      spool(2, '2026-12-20T00:00:00Z', 'pla', { vendor, name: 'PLA Basic', multi_color_hexes: '00FF00,0000FFCC' }),
      spool(3, undefined, 'PLA', { color_hex: 'ff0000' }),
      // One with no color still counts as a spool of its filament.
      spool(4, undefined, 'PETG', {}),
      spool(5, undefined, 'PLA', { color_hex: '123456' }, true),
      spool(6, undefined, 'Wax', { color_hex: '123456' }),
    ],
    database,
  )
  expect([...colors]).toEqual([
    ['QFA01', ['#00FF00', '#0000FF', '#FF0000']],
    ['QFA00', ['#FF0000']],
    ['QFG00', []],
  ])
})
