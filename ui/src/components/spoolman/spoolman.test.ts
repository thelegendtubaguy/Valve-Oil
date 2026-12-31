import { describe, expect, it } from 'vitest'
import { assignmentKey, isLoopback, registration, registrationCommand, selectableSpools, slotSpools, spoolChecks, spoolmanUrl, spoolNumber, toSpool, unwrapProxy, wholeGrams, type RawSpool } from './spoolman'

it('uses the printer registration settings and keeps catalog weight separate from an explicit starting weight', () => {
  expect(registration({ spools: {} })).toBeNull()
  expect(registration({ auto_create: false, starting_weight: 0 })).toEqual({ on: false, grams: 0 })
  expect(registration({ auto_create: true, starting_weight: 750 })).toEqual({ on: true, grams: 750 })
  expect(registrationCommand(false)).toBe('VO_SPOOL_LIBRARY AUTO_CREATE=0')
  expect(registrationCommand(true)).toBe('VO_SPOOL_LIBRARY AUTO_CREATE=1')
  expect(registrationCommand(true, '750')).toBe('VO_SPOOL_LIBRARY AUTO_CREATE=1 WEIGHT=750')
  for (const entry of ['', '0']) expect(registrationCommand(true, entry)).toBe('VO_SPOOL_LIBRARY AUTO_CREATE=1 WEIGHT=0')
  for (const entry of ['-1', '1.5', '100001', '5 SLOT=1']) expect(registrationCommand(true, entry)).toBeNull()
})

const vendor = { id: 1, registered: '2025-01-01T00:00:00Z', name: 'QIDI', empty_spool_weight: 180 }
const filament = { id: 1, registered: '2025-01-01T00:00:00Z', density: 1.24, diameter: 1.75, name: 'PLA Basic', material: 'PLA', vendor, weight: 1000, color_hex: '1d1d1f' }
const raw = (over: Partial<RawSpool> = {}): RawSpool => ({ id: 1, registered: '2025-01-02T00:00:00Z', filament, used_weight: 250, remaining_weight: 750, archived: false, ...over })

describe('toSpool', () => {
  it('derives the name, colors, lengths, and how full the spool is as Fluidd does', () => {
    const s = toSpool(raw())
    expect(s.filament_name).toBe('QIDI - PLA Basic')
    expect(s.filament.colors).toEqual(['#1d1d1f'])
    expect(s.initial_weight).toBe(1000)
    expect(s.spool_weight).toBe(180)
    expect(s.progress).toBe(75)
    // 1 kg of 1.75 mm PLA is about 335 m.
    expect(s.initial_length! / 1000).toBeCloseTo(335.3, 0)
    expect(s.remaining_length! / s.initial_length!).toBeCloseTo(0.75)
  })

  it('prefers multi-color hexes and falls back to the ID for a nameless filament', () => {
    const s = toSpool(raw({ id: 7, filament: { ...filament, name: undefined, vendor: undefined, multi_color_hexes: 'ff0000,00ff00' } }))
    expect(s.filament_name).toBe('7')
    expect(s.filament.colors).toEqual(['#ff0000', '#00ff00'])
  })
})

describe('unwrapProxy', () => {
  it('reads v2 responses, v2 errors, and bare v1 responses', () => {
    expect(unwrapProxy({ response: [1], error: null })).toEqual([1])
    expect(() => unwrapProxy({ response: null, error: { message: 'Spoolman unreachable' } })).toThrow('Spoolman unreachable')
    expect(unwrapProxy([1])).toEqual([1])
  })
})

describe("Spoolman's address", () => {
  it('replaces a loopback Spoolman host with the printer address', () => {
    expect(spoolmanUrl('127.0.0.1:7912', 'http://192.168.1.50')).toBe('http://192.168.1.50:7912/')
    expect(spoolmanUrl('http://localhost:7912', 'http://localhost:7125')).toBe('http://localhost:7912/')
    expect(spoolmanUrl('https://spoolman.lan/', 'http://192.168.1.50')).toBe('https://spoolman.lan/')
    expect(spoolmanUrl(undefined, 'http://192.168.1.50')).toBeUndefined()
    expect(spoolmanUrl('https://inventory.example/store', 'https://printer.example')).toBe('https://inventory.example/store')
    expect(spoolmanUrl('https://user@inventory.example', 'https://printer.example')).toBeUndefined()
  })

  it('knows loopback addresses', () => {
    for (const h of ['localhost', '127.0.0.1', '127.1.2.3', '[::1]', '::ffff:127.0.0.1', '::ffff:7f00:1']) expect(isLoopback(h), h).toBe(true)
    for (const h of ['192.168.1.50', 'spoolman.lan', '::ffff:c0a8:132', '128.0.0.1']) expect(isLoopback(h), h).toBe(false)
  })
})

it("calls a spool from another printer by that printer's current name, the one it had, or its number here", () => {
  const from = { id: 'p5', name: 'Old name', spool: 17 }
  expect(spoolNumber({ id: 4, started_on: from }, () => 'Plus 5')).toBe('Plus 5 #17')
  expect(spoolNumber({ id: 4, started_on: from }, () => undefined)).toBe('Old name #17')
  expect(spoolNumber({ id: 4, started_on: { id: 'p5', spool: 17 } }, () => undefined)).toBe('#4')
  expect(spoolNumber({ id: 4 }, () => 'Plus 5')).toBe('#4')
})

describe('selectableSpools', () => {
  const spools = [
    raw({ id: 1, last_used: '2025-03-01T00:00:00Z', location: 'Shelf' }),
    raw({ id: 2, filament: { ...filament, id: 2, material: 'PETG', name: 'Tough' }, last_used: '2025-02-01T00:00:00Z' }),
    raw({ id: 3, comment: 'drying' }),
    raw({ id: 4, archived: true }),
  ].map(toSpool)

  it('hides archived spools and searches the ID, comment, name, material, and vendor', () => {
    expect(selectableSpools(spools, '', null, { key: 'id', desc: false }).map((s) => s.id)).toEqual([1, 2, 3])
    expect(selectableSpools(spools, 'petg', null, { key: 'id', desc: false }).map((s) => s.id)).toEqual([2])
    expect(selectableSpools(spools, 'DRY', null, { key: 'id', desc: false }).map((s) => s.id)).toEqual([3])
    expect(selectableSpools(spools, '', 'PLA', { key: 'id', desc: false }).map((s) => s.id)).toEqual([1, 3])
  })

  it('sorts by a Fluidd column key either way, with missing values last', () => {
    expect(selectableSpools(spools, '', null, { key: 'last_used', desc: false }).map((s) => s.id)).toEqual([2, 1, 3])
    expect(selectableSpools(spools, '', null, { key: 'last_used', desc: true }).map((s) => s.id)).toEqual([1, 2, 3])
    expect(selectableSpools(spools, '', null, { key: 'filament.material', desc: true }).map((s) => s.id)).toEqual([1, 3, 2])
  })
})

describe('spoolChecks', () => {
  const spool = toSpool(raw())
  const warn = { mismatch: true, notEnough: true }
  it('warns of a material mismatch and too little filament left for the rest of the print', () => {
    expect(spoolChecks(spool, { state: 'printing', filamentUsed: 0, filamentTotal: 10000, filamentTypes: ['PETG'] }, warn)).toEqual(['mismatched_filament'])
    expect(spoolChecks(spool, { state: 'printing', filamentUsed: 0, filamentTotal: 400000, filamentTypes: ['PLA'] }, warn)).toEqual(['no_filament'])
    // What's already printed doesn't count.
    expect(spoolChecks(spool, { state: 'printing', filamentUsed: 200000, filamentTotal: 400000, filamentTypes: ['PLA'] }, warn)).toEqual([])
  })
  it('asks when the file says nothing of its length, and not once the print ended', () => {
    expect(spoolChecks(spool, { state: 'standby', filamentUsed: 0, filamentTotal: undefined, filamentTypes: [] }, warn)).toEqual(['no_required_length'])
    expect(spoolChecks(spool, { state: 'complete', filamentUsed: 0, filamentTotal: 400000, filamentTypes: ['PETG'] }, warn)).toEqual([])
    expect(spoolChecks(spool, { state: 'printing', filamentUsed: 0, filamentTotal: 400000, filamentTypes: ['PETG'] }, { mismatch: false, notEnough: false })).toEqual([])
  })
})

describe('slotSpools', () => {
  it("reads vo_spool_library's spools and loaded slot, ignoring anything malformed", () => {
    const s = slotSpools({ place: 'spoolman', loaded_slot: 'slot1', spools: { slot5: 12, slot0: 1, slot16: 3, slot17: 4, slotx: 5, slot2: 0 }, needs_spool: ['slot3', 'slot5', 'slot20', 7] }, 'spoolman')!
    expect(s.loadedSlot).toBe(1)
    expect([...s.spools]).toEqual([
      [0, 1],
      [5, 12],
      [16, 3],
    ])
    expect([...s.needsSpool]).toEqual([3])
    expect(slotSpools({ place: 'library', loaded_slot: null, spools: {} }, 'library')).toEqual({ loadedSlot: null, spools: new Map(), needsSpool: new Set() })
    expect(slotSpools(undefined, 'spoolman')).toBeNull()
  })

  it('gives no spools from another place, whose numbers mean other spools', () => {
    const spools = { slot0: 1 }
    expect(slotSpools({ place: 'library', spools }, 'spoolman')).toBeNull()
    expect(slotSpools({ place: 'spoolman', spools }, 'library')).toBeNull()
    expect(slotSpools({ place: null, spools }, 'library')).toBeNull()
  })
})

describe('assignmentKey', () => {
  const status = { place: 'spoolman', loaded_slot: 'slot1', spools: { slot0: 1, slot1: 2 }, needs_spool: ['slot3'], auto_create: false, starting_weight: 0 }
  const key = (over: Record<string, unknown> = {}) => assignmentKey(slotSpools({ ...status, ...over }, 'spoolman'))

  it('ignores registration settings', () => {
    expect(key({ auto_create: true, starting_weight: 750 })).toBe(key())
  })

  it("changes with the loaded slot, a slot's spool or the slots needing a spool", () => {
    for (const over of [{ loaded_slot: 'slot0' }, { loaded_slot: null }, { spools: { slot0: 1, slot1: 3 } }, { spools: { slot0: 1 } }, { needs_spool: [] }, { needs_spool: ['slot3', 'slot4'] }])
      expect(key(over)).not.toBe(key())
    expect(assignmentKey(null)).toBeNull()
  })
})

describe('wholeGrams', () => {
  it('takes whole grams from 0 to the most the spool holds', () => {
    expect(wholeGrams('0', 1000)).toBe(0)
    expect(wholeGrams(' 420 ', 1000)).toBe(420)
    expect(wholeGrams('1000', 1000)).toBe(1000)
    for (const text of ['', '1001', '-1', '12.5', '1e3', 'abc']) expect(wholeGrams(text, 1000)).toBeNull()
  })
})
