import { expect, it } from 'vitest'
import { addHotend, hotendName, hotendTypes, otherNozzle, readHotends, removeHotends } from './hotend'

const LISTED = [
  { id: 'bimetal-0.4', type: 'bimetal', name: 'Bimetal', size: 0.4, own: false },
  { id: 'tungsten-0.6', type: 'tungsten', name: 'Tungsten carbide', size: 0.6, own: false },
  { id: 'own1', type: 'own', name: 'Maker HF', size: 0.6, own: true },
  { id: 'own2', type: 'own', name: 'Maker HF', size: 0.25, own: true },
]

it('groups the sizes of a type, and leaves out what it cannot read', () => {
  const all = readHotends([...LISTED, { id: 'own3', name: 'No size' }, null])
  expect(hotendTypes(all).map(({ name, hotends }) => [name, hotends.map((h) => h.size)])).toEqual([['Bimetal', [0.4]], ['Tungsten carbide', [0.6]], ['Maker HF', [0.25, 0.6]]])
  expect(hotendName(all[1])).toBe('Tungsten carbide 0.6 mm')
  expect(readHotends(undefined)).toEqual([])
})

it('sends any name as one parameter', () => {
  expect(addHotend([], '  5" \\ HF; #1 ', 0.4)).toBe('VO_HOTEND NAME="5\\" \\\\ HF; #1" SIZE=0.4')
  expect(removeHotends(readHotends(LISTED).filter((h) => h.own))).toBe('VO_HOTEND REMOVE=own1\nVO_HOTEND REMOVE=own2')
})

it('chooses a listed hotend rather than adding it again', () => {
  // QIDI's have their translated names here.
  const all = readHotends(LISTED).map((h) => (h.id === 'bimetal-0.4' ? { ...h, name: 'Биметалл' } : h))
  expect(addHotend(all, ' биметалл ', 0.4)).toBe('VO_HOTEND SET=bimetal-0.4')
  expect(addHotend(all, 'maker hf', 0.25)).toBe('VO_HOTEND SET=own2')
  expect(addHotend(all, 'Maker HF', 0.4)).toBe('VO_HOTEND NAME="Maker HF" SIZE=0.4')
})

it("tells a file for another nozzle size, and says nothing without one", () => {
  const [fitted] = readHotends(LISTED)
  expect([0.6, '0.60', 0.4, '0.4', null, undefined, '', 0].map((nozzle) => otherNozzle(nozzle, fitted))).toEqual([0.6, 0.6, null, null, null, null, null, null])
  expect(otherNozzle(0.6, null)).toBeNull()
})
