// Ported from the Valve Oil Fluidd fork (GPL-3.0), src/workers/__tests__/parseGcode.spec.ts at
// github.com/thelegendtubaguy/fluidd qidi@6405679. Keep behavior in step with the fork.
// Valve Oil UI's own cases follow the fork's: the zip builder below (the fork's 3MF case builds its archive inline),
// and the 'object outlines' and '3MF archives' blocks at the end.
import { afterEach, describe, expect, it, vi } from 'vitest'
import parseGcode, { LargeGcode } from '../parseGcode'
import { extract3mfGcode, is3mfUrl } from '../gcode-3mf'
import { ExtrusionRole, MoveFlags } from '../../components/gcode-preview/types'
import { deflateRawSync } from 'node:zlib'

// a trailing newline is required; the reader only emits complete lines
const encode = (lines: readonly string[]) => new TextEncoder().encode(`${lines.join('\n')}\n`)

// A zip archive of the given entries, each stored as is or deflated, then the central directory.
const zip = (entries: readonly { name: string, data: Uint8Array, deflate?: boolean }[]): ArrayBuffer => {
  const locals: Uint8Array[] = []
  const centrals: Uint8Array[] = []
  let offset = 0

  for (const entry of entries) {
    const method = entry.deflate ? 8 : 0
    const name = new TextEncoder().encode(entry.name)
    const stored = entry.deflate ? new Uint8Array(deflateRawSync(entry.data)) : entry.data
    const local = new DataView(new ArrayBuffer(30))
    const central = new DataView(new ArrayBuffer(46))

    local.setUint32(0, 0x04034b50, true)
    local.setUint16(8, method, true)
    local.setUint32(18, stored.length, true)
    local.setUint32(22, entry.data.length, true)
    local.setUint16(26, name.length, true)
    central.setUint32(0, 0x02014b50, true)
    central.setUint16(10, method, true)
    central.setUint32(20, stored.length, true)
    central.setUint32(24, entry.data.length, true)
    central.setUint16(28, name.length, true)
    central.setUint32(42, offset, true)
    locals.push(new Uint8Array(local.buffer), name, stored)
    centrals.push(new Uint8Array(central.buffer), name)
    offset += 30 + name.length + stored.length
  }

  const directorySize = centrals.reduce((sum, part) => sum + part.length, 0)
  const end = new DataView(new ArrayBuffer(22))

  end.setUint32(0, 0x06054b50, true)
  end.setUint16(10, entries.length, true)
  end.setUint32(12, directorySize, true)
  end.setUint32(16, offset, true)

  const parts = [...locals, ...centrals, new Uint8Array(end.buffer)]
  const archive = new Uint8Array(parts.reduce((sum, part) => sum + part.length, 0))

  parts.reduce((position, part) => {
    archive.set(part, position)

    return position + part.length
  }, 0)

  return archive.buffer
}

const parse = async (lines: readonly string[], onProgress: (filePosition: number) => void = () => {}) => {
  const encoded = encode(lines)

  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
    ok: true,
    body: new ReadableStream<Uint8Array>({
      start (controller) {
        controller.enqueue(encoded)
        controller.close()
      }
    })
  }))

  return parseGcode('test.gcode', encoded.length, onProgress)
}

describe('parseGcode', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('reads the G-code out of a sliced 3MF archive', async () => {
    // A minimal zip: a stored model entry, then the deflated plate G-code.
    const archive = zip([
      { name: '3D/3dmodel.model', data: new TextEncoder().encode('<model/>') },
      { name: 'Metadata/plate_1.gcode', data: encode(['G28', 'G1 Z0.2', 'G1 X5 Y5', 'G1 X10 E1']), deflate: true }
    ])
    const progress: number[] = []

    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: true,
      body: new ReadableStream<Uint8Array>(),
      arrayBuffer: async () => archive
    }))

    const { moves } = await parseGcode('/server/files/gcodes/test.gcode.3mf?token=x', archive.byteLength, position => progress.push(position))

    expect(moves.length).toBe(4)
    expect(progress[progress.length - 1]).toBe(archive.byteLength)
  })

  // Valve Oil UI: a 3MF's G-code can be many times its download, and it's the G-code's size that parsing holds.
  it('stops before parsing a 3MF whose G-code is above the limit', async () => {
    const gcode = encode(Array.from({ length: 2000 }, (_, i) => `G1 X${i % 100} Y${i % 50} E${i}`))
    const archive = zip([{ name: 'Metadata/plate_1.gcode', data: gcode, deflate: true }])
    const progress: number[] = []

    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: true,
      body: new ReadableStream<Uint8Array>(),
      arrayBuffer: async () => archive
    }))

    expect(archive.byteLength).toBeLessThan(gcode.length / 2)
    const url = '/server/files/gcodes/test.gcode.3mf'
    const error = await parseGcode(url, archive.byteLength, position => progress.push(position), undefined, archive.byteLength).catch((e: unknown) => e)

    expect(error).toBeInstanceOf(LargeGcode)
    expect((error as LargeGcode).size).toBe(gcode.length)
    expect(progress).toEqual([])
    expect((await parseGcode(url, archive.byteLength, () => {}, undefined, gcode.length)).moves.length).toBe(2000)
  })

  it('parses moves into a columnar store', async () => {
    const { moves } = await parse([
      'G28',
      'G1 Z0.2',
      'G1 X5 Y5',
      'G1 X10 E1'
    ])

    expect(moves.length).toBe(4)

    for (const column of [moves.x, moves.y, moves.z, moves.tool, moves.flags, moves.role, moves.speed, moves.fan, moves.filePosition]) {
      expect(column).toHaveLength(moves.length)
    }

    // i/j are truncated after the last arc move, of which there are none here
    expect(moves.i).toHaveLength(0)
    expect(moves.j).toHaveLength(0)
  })

  it('forward fills positions across moves', async () => {
    const { moves } = await parse([
      'G1 X5 Y5',
      'G1 X10',
      'G1 Y20'
    ])

    expect([...moves.x]).toEqual([5, 10, 10])
    expect([...moves.y]).toEqual([5, 5, 20])
  })

  it('packs move flags', async () => {
    const { moves } = await parse([
      'G17',
      'G1 X10 Y10 E1',
      'G10',
      'G11',
      'G2 X20 Y10 I5 J0 E2'
    ])

    expect(moves.length).toBe(4)
    expect(moves.flags[0]).toBe(MoveFlags.Extruding)
    expect(moves.flags[1]).toBe(MoveFlags.Retracting)
    expect(moves.flags[2]).toBe(MoveFlags.Extruding)
    expect(moves.flags[3]).toBe(MoveFlags.Extruding | MoveFlags.Arc | MoveFlags.Clockwise)

    expect(moves.i).toHaveLength(4)
    expect(moves.i[3]).toBe(5)
  })

  it('records strictly increasing file positions', async () => {
    const { moves } = await parse([
      'G1 X1',
      'G1 X2',
      'G1 X3',
      'G1 X4'
    ])

    for (let index = 1; index < moves.length; index++) {
      expect(moves.filePosition[index]).toBeGreaterThan(moves.filePosition[index - 1])
    }
  })

  it('keeps each layer file position aligned with its move', async () => {
    const { moves, layers } = await parse([
      'SET_PRINT_STATS_INFO CURRENT_LAYER=1',
      'G1 X10 Y10 E1',
      'SET_PRINT_STATS_INFO CURRENT_LAYER=2',
      'G1 Z0.2',
      'G1 X20 Y20 E2'
    ])

    expect(layers).toHaveLength(2)

    for (const layer of layers) {
      expect(layer.filePosition).toBe(moves.filePosition[layer.move])
    }

    // the first layer has no preceding move to anchor to
    expect(layers[0].move).toBe(0)
  })

  it('reports bounds once layers exist', async () => {
    const { bounds } = await parse([
      'SET_PRINT_STATS_INFO CURRENT_LAYER=1',
      'G1 X10 Y10 E1',
      'G1 X30 Y40 E2',
      'SET_PRINT_STATS_INFO CURRENT_LAYER=2',
      'G1 Z0.2',
      'G1 X20 Y20 E3'
    ])

    expect(bounds).toEqual({
      x: { min: 10, max: 30 },
      y: { min: 10, max: 40 }
    })
  })

  it('collects tools in sorted order', async () => {
    const { moves, tools } = await parse([
      'T1',
      'G1 X10 E1',
      'T0',
      'G1 X20 E2'
    ])

    expect(tools).toEqual([0, 1])
    expect([...moves.tool]).toEqual([1, 0])
  })

  it.each([
    ['G17', true],
    ['G18', false],
    ['G19', false]
  ])('records an arc only on the xy plane (%s)', async (planeCommand, isArc) => {
    const { moves } = await parse([
      planeCommand,
      'G2 X20 Y10 I5 J0 E1'
    ])

    expect((moves.flags[0] & MoveFlags.Arc) !== 0).toBe(isArc)
  })

  it('converts an r-form arc to centre offsets', async () => {
    const { moves } = await parse(['G2 X10 Y0 R5 E1'])

    expect(moves.flags[0] & MoveFlags.Arc).toBeTruthy()
    expect(moves.i[0]).toBeCloseTo(5, 5)
  })

  it('falls back to a line when the radius cannot span the move', async () => {
    const { moves } = await parse(['G2 X10 Y0 R1 E1'])

    expect(moves.length).toBe(1)
    expect(moves.flags[0] & MoveFlags.Arc).toBe(0)
  })

  it('returns an empty result for a file with no moves', async () => {
    const result = await parse([
      '; a comment',
      '',
      'M117 hello'
    ])

    expect(result.moves.length).toBe(0)
    expect(result.layers).toHaveLength(0)
    expect(result.parts).toHaveLength(0)
    expect(result.tools).toHaveLength(0)
    expect(result.roles).toHaveLength(0)
    expect(result.speedRange).toBeNull()
    expect(result.fanRange).toBeNull()
    expect(result.bounds).toBeNull()
    expect(result.truncated).toBe(false)
  })

  it('reports progress up to the final file position', async () => {
    const onProgress = vi.fn()
    const lines = ['G1 X1', 'G1 X2']

    await parse(lines, onProgress)

    expect(onProgress).toHaveBeenLastCalledWith(encode(lines).length)
  })

  it.each([
    ['TYPE:External perimeter', ExtrusionRole.ExternalPerimeter],
    [' FEATURE: Outer wall', ExtrusionRole.ExternalPerimeter],
    ['@AreaBegin "Skirt" 1', ExtrusionRole.Skirt],
    ['TYPE:Something new', ExtrusionRole.None]
  ])('records the role set by ;%s', async (comment, role) => {
    const { moves, roles } = await parse([
      `;${comment}`,
      'G1 X10 E1',
      'G1 X20 E2'
    ])

    expect([...moves.role]).toEqual([role, role])
    expect(roles).toEqual([role])
  })

  it.each([
    'LAYER_CHANGE',
    '\'quoted text\''
  ])('keeps the current role on ;%s', async (comment) => {
    const { moves } = await parse([
      ';TYPE:Solid infill',
      `;${comment}`,
      'G1 X10 E1'
    ])

    expect([...moves.role]).toEqual([ExtrusionRole.SolidInfill])
  })

  it('collects only the roles of extruding moves', async () => {
    const { moves, roles } = await parse([
      ';TYPE:Solid infill',
      'G1 X10 E1',
      ';TYPE:Perimeter',
      'G1 X20',
      ';TYPE:Skirt/Brim',
      'G1 X30 E2 ; trailing comment',
      '; not a role',
      'G1 X40 E3'
    ])

    expect([...moves.role]).toEqual([
      ExtrusionRole.SolidInfill,
      ExtrusionRole.Perimeter,
      ExtrusionRole.Skirt,
      ExtrusionRole.Skirt
    ])
    expect(roles).toEqual([ExtrusionRole.SolidInfill, ExtrusionRole.Skirt])
  })

  it('ignores role comments trailing a command', async () => {
    const { moves } = await parse([
      ';TYPE:Solid infill',
      'G1 X10 E1 ;TYPE:Perimeter',
      'G1 X20 E2'
    ])

    expect([...moves.role]).toEqual([ExtrusionRole.SolidInfill, ExtrusionRole.SolidInfill])
  })

  it('records sticky feedrates and the extruding speed range', async () => {
    const { moves, speedRange } = await parse([
      'G1 F1200',
      'G1 X10 E1',
      'G0 X20 F9000',
      'G1 X30 E2 F600',
      'G2 X40 Y0 I5 J0 E3 F1800',
      'G1 X50 F70000'
    ])

    expect([...moves.speed]).toEqual([1200, 9000, 600, 1800, 65535])
    expect(speedRange).toEqual({ min: 600, max: 1800, count: 3 })
  })

  it.each([
    [['G1 X10 E1 F600', 'G1 X20 E2'], { min: 600, max: 600, count: 1 }],
    [['G1 X10 E1 F600', 'G1 X20 E2 F1200', 'G1 X30 E3 F600'], { min: 600, max: 1200, count: 2 }]
  ])('counts few distinct extruding speeds exactly', async (lines, expected) => {
    const { speedRange } = await parse(lines)

    expect(speedRange).toEqual(expected)
  })

  it('records sticky fan speeds like Klipper', async () => {
    const { moves, fanRange } = await parse([
      'G1 X10 E1',
      'M106 S127',
      'G1 X20 E2',
      'G0 X30',
      'M106',
      'G1 X40 E3',
      'M106 P2 S0',
      'G1 X50 E4',
      'M106 S255',
      'G0 X60',
      'M107',
      'G1 X70 E5'
    ])

    expect([...moves.fan]).toEqual([0, 127, 127, 255, 0, 255, 0])
    expect(fanRange).toEqual({ min: 0, max: 255, count: 3 })
  })

  // Valve Oil UI: the move arrays start sized for 20 bytes a move, so moves shorter than that outgrow them.
  it('reads a file with more moves than the arrays start with room for', async () => {
    const lines = Array.from({ length: 40_000 }, (_, i) => [
      ...(i % 1000 ? [] : [`T${(i / 1000) % 4}`, `M106 S${i / 200}`, `G1 F${600 + i / 100}`, i % 2000 ? ';TYPE:Outer wall' : ';TYPE:Sparse infill', `G1 Z${i / 1000}`]),
      i % 999 ? `G1 X${i % 97}` : `G2 X${i % 97} Y${i % 89} I${1 + (i % 7)} J2 E${i}`
    ]).flat()
    const parsed = await parse(lines)

    expect(parsed.moves.length).toBeGreaterThan(40_000)
    expect(parsed.moves.length).toBeGreaterThan(1.5 * Math.max(1 << 14, encode(lines).length / 20))

    // The same moves with a comment after them that makes the file big enough for arrays that never grow.
    const roomy = await parse([...lines, `;${'-'.repeat(1_000_000)}`])

    expect(parsed.moves).toEqual(roomy.moves)
  })

  // Valve Oil UI: EXCLUDE_OBJECT_DEFINE gives the preview each object's outline (the name isn't kept; excluding an
  // object uses the name Klipper reports). These cover the quoting the parser's word splitter (shlex.ts) handles.
  describe('object outlines', () => {
    const outline = [{ x: 1, y: 2 }, { x: 3, y: 4 }, { x: 5, y: 6 }]

    it.each([
      ['as slicers write it', 'EXCLUDE_OBJECT_DEFINE NAME=part_1_id_0_copy_0 CENTER=3,4 POLYGON=[[1,2],[3,4],[5,6]]'],
      ['in lower case', 'exclude_object_define name=part_1 polygon=[[1,2],[3,4],[5,6]]'],
      ['with extra spaces and a trailing comment', '  EXCLUDE_OBJECT_DEFINE   NAME=part_1   POLYGON=[[1,2],[3,4],[5,6]]   ; first object'],
      ['with double-quoted values holding spaces', 'EXCLUDE_OBJECT_DEFINE NAME="part 1" POLYGON="[[1, 2], [3, 4], [5, 6]]"'],
      ['with single-quoted values holding spaces', 'EXCLUDE_OBJECT_DEFINE NAME=\'part 1\' POLYGON=\'[[1, 2], [3, 4], [5, 6]]\''],
      ['after a name with escaped quotes', 'EXCLUDE_OBJECT_DEFINE NAME="6\\" bracket" POLYGON=[[1,2],[3,4],[5,6]]']
    ])('reads an outline %s', async (_, line) => {
      const { parts } = await parse([line, 'G1 X10 E1'])

      expect(parts).toEqual([{ polygon: outline }])
    })

    it('keeps the objects in file order', async () => {
      const { parts } = await parse([
        'EXCLUDE_OBJECT_DEFINE NAME=a POLYGON=[[0,0],[10,0],[10,10]]',
        'EXCLUDE_OBJECT_DEFINE NAME=b POLYGON=[[20,20],[30,20],[30,30]]',
        'G1 X10 E1'
      ])

      expect(parts).toEqual([
        { polygon: [{ x: 0, y: 0 }, { x: 10, y: 0 }, { x: 10, y: 10 }] },
        { polygon: [{ x: 20, y: 20 }, { x: 30, y: 20 }, { x: 30, y: 30 }] }
      ])
    })

    it.each([
      ['no outline', 'EXCLUDE_OBJECT_DEFINE NAME=a CENTER=3,4'],
      ['an empty outline value', 'EXCLUDE_OBJECT_DEFINE NAME=a POLYGON='],
      ['an outline cut short', 'EXCLUDE_OBJECT_DEFINE NAME=a POLYGON=[[1,2],[3,'],
      ['points with three coordinates', 'EXCLUDE_OBJECT_DEFINE NAME=a POLYGON=[[1,2,3],[4,5,6]]'],
      ['a single point instead of a list', 'EXCLUDE_OBJECT_DEFINE NAME=a POLYGON=[1,2]'],
      ['coordinates given as text', 'EXCLUDE_OBJECT_DEFINE NAME=a POLYGON=\'[["1","2"],["3","4"]]\'']
    ])('skips an object with %s and reads the rest of the file', async (_, line) => {
      const { parts, moves } = await parse([
        line,
        'EXCLUDE_OBJECT_DEFINE NAME=b POLYGON=[[1,2],[3,4],[5,6]]',
        'G1 X10 E1'
      ])

      expect(parts).toEqual([{ polygon: outline }])
      expect(moves.length).toBe(1)
    })
  })
})

// Valve Oil UI: the 3MF reader on its own.
describe('3MF archives', () => {
  const text = (value: string) => new TextEncoder().encode(value)

  it('reads a stored G-code entry', async () => {
    const { body, size } = extract3mfGcode(zip([
      { name: 'Metadata/plate_1.png', data: text('png') },
      { name: 'Metadata/plate_1.gcode', data: text('G1 X1\n') }
    ]))

    expect(size).toBe(6)
    expect(await new Response(body).text()).toBe('G1 X1\n')
  })

  it('reads the plate asked for of several, else the first', async () => {
    const archive = zip([
      { name: 'Metadata/plate_1.gcode', data: text('G1 X1\n') },
      { name: 'Metadata/plate_12.gcode', data: text('G1 X12\n') },
      { name: 'Metadata/plate_2.gcode', data: text('G1 X2\n') }
    ])
    const read = (plate?: string) => new Response(extract3mfGcode(archive, plate).body).text()

    expect(await read('2')).toBe('G1 X2\n')
    expect(await read()).toBe('G1 X1\n')
    expect(await read('7')).toBe('G1 X1\n')
  })

  it('refuses an archive without G-code or a zip directory', () => {
    expect(() => extract3mfGcode(zip([{ name: '3D/3dmodel.model', data: text('<model/>') }]))).toThrow()
    expect(() => extract3mfGcode(new ArrayBuffer(64))).toThrow()
  })

  it('recognises 3MF URLs by path', () => {
    expect(is3mfUrl('http://printer/server/files/gcodes/a%20b.gcode.3mf?x=1')).toBe(true)
    expect(is3mfUrl('/server/files/gcodes/a.gcode')).toBe(false)
  })
})
