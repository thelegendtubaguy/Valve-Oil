import { describe, expect, it } from 'vitest'
import type { VoFilament, VoFilamentOrigin } from '../../../state/filament-library-model'
import type { QidiBoxSlot } from '../../../qidi/qidi-box'
import { filterOptions, foundRows, libraryRows, NONE_PICKED, rowsByFamily, togglePick, type LibraryRow } from './library-filters'

const filament = (id: string, vendor: string, name: string, type: string, more: { origin?: VoFilamentOrigin; box?: number } = {}) =>
  ({ id, name: `${vendor} ${name}`, origin: more.origin ?? 'valve_oil', inUse: [], entry: { filament_id: id, filament_vendor: vendor, type, box_temperature_range_high: more.box ?? 0 } }) as unknown as VoFilament
const slot = (index: number, label: string, filamentId: string | null, color: string | null, present = true) => ({ index, label, filamentId, colors: color ? [color] : [], gradient: false, present }) as unknown as QidiBoxSlot

const FILAMENTS = [
  filament('QFA01', 'QIDI', 'PLA Basic', 'PLA'),
  filament('QFA02', 'Generic', 'PLA', 'PLA'),
  filament('QFA03', 'Bambu', 'PLA-CF', 'PLA-CF'),
  filament('QFB01', 'Bambu', 'ABS', 'ABS', { box: 65 }),
  filament('QFJ00', 'acme', 'Bendy', 'TPU', { origin: 'own' }),
  filament('QFC01', 'QIDI', 'Support For PLA', 'PLA-S'),
]
// 1A has QIDI PLA Basic, 1B is empty with ABS still saved, and the external spool has Bambu ABS.
const SLOTS = [slot(0, '1A', 'QFA01', '#1D1D1F'), slot(1, '1B', 'QFA02', '#FFFFFF', false), slot(16, 'Ext', 'QFB01', '#ff0000')]
const SPOOLS = new Map([['QFA01', ['F5D90A', '1D1D1F']], ['QFA03', ['0000FF']], ['QFJ00', []]])
const rows = libraryRows(FILAMENTS, SLOTS, SPOOLS)
const ids = (found: readonly LibraryRow[]) => found.map((r) => r.f.id)
const options = (picked = NONE_PICKED, search = '') => (filter: 'material' | 'brand' | 'color' | 'show') => Object.fromEntries(filterOptions(rows, search, picked, filter).map((o) => [o.value, o.count]))

describe('the filament library', () => {
  it("has the colors of the slots holding a filament, then its spools', each once", () => {
    expect(rows.map((r) => r.colors)).toEqual([['#1D1D1F', '#F5D90A'], [], ['#0000FF'], ['#FF0000'], [], []])
    expect(rows.map((r) => r.slots)).toEqual([['1A'], [], [], ['Ext'], [], []])
  })

  it('offers what each filter finds, in order, and nothing that finds none', () => {
    const all = options()
    expect(Object.entries(all('material'))).toEqual([['PLA', 4], ['ABS', 1], ['TPU', 1]])
    expect(Object.entries(all('brand'))).toEqual([['Generic', 1], ['acme', 1], ['Bambu', 2], ['QIDI', 2]])
    expect(Object.entries(all('color'))).toEqual([['black', 1], ['red', 1], ['yellow', 1], ['blue', 1]])
    expect(Object.entries(all('show'))).toEqual([['spool', 4], ['slot', 2], ['yours', 1], ['fiber', 1], ['support', 1], ['flexible', 1], ['heats_box', 1]])
  })

  it("finds any of a filter's picks, and all of Show's", () => {
    const pick = (...picks: [Parameters<typeof togglePick>[1], string][]) => picks.reduce((p, [filter, value]) => togglePick(p, filter, value), NONE_PICKED)
    expect(ids(foundRows(rows, '', pick(['material', 'ABS'], ['material', 'TPU'])))).toEqual(['QFB01', 'QFJ00'])
    expect(ids(foundRows(rows, '', pick(['color', 'red'], ['color', 'black'])))).toEqual(['QFA01', 'QFB01'])
    expect(ids(foundRows(rows, '', pick(['show', 'spool'], ['show', 'fiber'])))).toEqual(['QFA03'])
    expect(ids(foundRows(rows, '', pick(['material', 'PLA'], ['brand', 'Bambu'])))).toEqual(['QFA03'])
    expect(togglePick(pick(['brand', 'QIDI']), 'brand', 'QIDI')).toEqual(NONE_PICKED)
  })

  it('counts an option with the other filters and the search as they are', () => {
    const bambu = togglePick(NONE_PICKED, 'brand', 'Bambu')
    expect(options(bambu)('material')).toEqual({ PLA: 1, ABS: 1 })
    // Another brand would be added to it.
    expect(options(bambu)('brand')).toEqual({ Generic: 1, acme: 1, Bambu: 2, QIDI: 2 })
    // A picked option stays to be turned off, though nothing has it now.
    expect(options(togglePick(bambu, 'color', 'black'))('color')).toEqual({ black: 0, red: 1, blue: 1 })
    expect(options(togglePick(NONE_PICKED, 'show', 'slot'))('show')).toEqual({ spool: 2, slot: 2, heats_box: 1 })
    expect(options(NONE_PICKED, 'support')('material')).toEqual({ PLA: 1 })
  })

  it('searches brand, name, type, and ID, each word anywhere', () => {
    expect(ids(foundRows(rows, ' basic qidi ', NONE_PICKED))).toEqual(['QFA01'])
    expect(ids(foundRows(rows, 'qfj', NONE_PICKED))).toEqual(['QFJ00'])
    expect(ids(foundRows(rows, 'petg', NONE_PICKED))).toEqual([])
  })

  it('goes by material, with what is in a slot first, then what has a spool, then by brand', () => {
    expect(rowsByFamily(rows).map(({ family, rows }) => [family, ids(rows)])).toEqual([['PLA', ['QFA01', 'QFA03', 'QFA02', 'QFC01']], ['ABS', ['QFB01']], ['TPU', ['QFJ00']]])
  })

  it('has only the slots while the printer keeps no spools', () => {
    const none = libraryRows(FILAMENTS, SLOTS, null)
    expect(filterOptions(none, '', NONE_PICKED, 'show').map((o) => o.value)).not.toContain('spool')
    expect(filterOptions(none, '', NONE_PICKED, 'color').map((o) => o.value)).toEqual(['black', 'red'])
    expect(ids(rowsByFamily(none)[0].rows)).toEqual(['QFA01', 'QFA02', 'QFA03', 'QFC01'])
  })

  it('keeps a filament with no type, after every material', () => {
    const odd = libraryRows([filament('QFJ01', 'acme', 'Mystery', ''), ...FILAMENTS], [], null)
    expect(rowsByFamily(odd).at(-1)).toMatchObject({ family: '', rows: [{ f: { id: 'QFJ01' } }] })
  })
})
