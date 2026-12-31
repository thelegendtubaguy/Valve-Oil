import { describe, expect, it, vi } from 'vitest'

vi.mock('./printer', async () => (await import('./test-moonraker')).printerMock)
import { thumbnailUrl, type FileMeta } from './files'
import { metaOfPlate, metaOfPlates } from './plates'

const meta = (relative_path: string) => ({ thumbnails: [{ width: 300, height: 300, size: 1, relative_path }] }) as FileMeta

describe('thumbnailUrl', () => {
  it("takes a G-code file's thumbnail from its own folder", () => {
    expect(thumbnailUrl('USB/part.gcode', meta('.thumbs/part-300x300.png')))
      .toBe('/server/files/gcodes/USB/.thumbs/part-300x300.png')
    expect(thumbnailUrl('part.gcode', meta('.thumbs/part-300x300.png')))
      .toBe('/server/files/gcodes/.thumbs/part-300x300.png')
  })

  it("takes a .3mf's thumbnail from the G-code folder, as QIDI's Moonraker gives it (issue #547)", () => {
    expect(thumbnailUrl('USB/part.gcode.3mf', meta('.thumbs/USB/part.gcode/plate_1.png')))
      .toBe('/server/files/gcodes/.thumbs/USB/part.gcode/plate_1.png')
    expect(thumbnailUrl('part.gcode.3mf', meta('.thumbs/part.gcode/plate_1.png')))
      .toBe('/server/files/gcodes/.thumbs/part.gcode/plate_1.png')
  })
})

describe('metaOfPlate', () => {
  const file = {
    ...meta('.thumbs/USB/part.gcode/plate_1.png'),
    estimated_time: 22680,
    filament_type: 'PETG;PLA',
    filament_weights: [122.5],
    vo_plates: [
      { index: 1, estimated_time: 22680, filament_total: 41250, filament_weights: [122.5] },
      { index: 2, estimated_time: 14040, filament_total: 27500, filament_weights: null },
    ],
  } as FileMeta

  it("gives the printing plate's numbers and picture", () => {
    const second = metaOfPlate(file, '2')
    expect(second).toMatchObject({ estimated_time: 14040, filament_total: 27500, filament_type: 'PETG;PLA', filament_weights: null })
    expect(thumbnailUrl('USB/part.gcode.3mf', second)).toBe('/server/files/gcodes/.thumbs/USB/part.gcode/plate_2.png')
  })

  it('adds the plates up for a print of the whole file', () => {
    const plates = file.vo_plates as object[]
    const both = { ...file, vo_plates: [{ ...plates[0], used_extruders: [0] }, { ...plates[1], used_extruders: [2], filament_weights: [0, 0, 80] }] } as FileMeta
    expect(metaOfPlates(both)).toMatchObject({ estimated_time: 36720, filament_total: 68750, used_extruders: [0, 2], filament_weights: [122.5, 0, 80] })
    expect(metaOfPlates(file)?.filament_weights).toBeNull()
    const single = meta('.thumbs/part.gcode/plate_2.png')
    expect(metaOfPlates(single)).toBe(single)
  })

  it("keeps the file's own without that plate", () => {
    expect(metaOfPlate(file, '7')).toBe(file)
    expect(metaOfPlate(file, undefined)).toBe(file)
    const single = meta('.thumbs/part.gcode/plate_2.png')
    expect(metaOfPlate(single, '2')).toBe(single)
    expect(metaOfPlate(null, '2')).toBeNull()
  })
})

describe('thumbnailUrl picks the smallest thumbnail that fills the space', () => {
  const thumbs = (...widths: number[]) => ({ modified: 1700000000, thumbnails: widths.map((w) => ({ width: w, height: w, size: 1, relative_path: `.thumbs/part-${w}x${w}.png` })) }) as FileMeta
  const pick = (meta: FileMeta, minWidth: number, dpr = 1) => {
    vi.stubGlobal('window', { devicePixelRatio: dpr })
    try {
      return /part-(\d+)x/.exec(thumbnailUrl('part.gcode', meta, minWidth) ?? '')?.[1]
    } finally {
      vi.unstubAllGlobals()
    }
  }

  it('takes the 96 px one for a 40 px row on a 2x screen, rather than the largest', () => {
    expect(pick(thumbs(32, 96, 300), 40, 2)).toBe('96')
    expect(pick(thumbs(32, 96, 300), 40, 1)).toBe('96')
    expect(pick(thumbs(32, 96, 300), 200, 2)).toBe('300')
  })

  it('falls back to the largest up to 400 px, then the largest of all', () => {
    expect(pick(thumbs(32, 300, 1024), 200, 2)).toBe('300')
    expect(pick(thumbs(32, 1024), 48, 1)).toBe('1024')
    expect(pick(thumbs(32), 300, 2)).toBe('32')
  })

  it("carries the file's modified time, so a file uploaded again under the same name shows its new picture", () => {
    vi.stubGlobal('window', { devicePixelRatio: 1 })
    expect(thumbnailUrl('part.gcode', thumbs(300), 100)).toBe('/server/files/gcodes/.thumbs/part-300x300.png?v=1700000000')
    vi.unstubAllGlobals()
  })
})
