import { describe, expect, it, vi } from 'vitest'

vi.mock('./printer', async () => (await import('./test-moonraker')).printerMock)
import { thumbnailUrl, type FileMeta } from './files'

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
