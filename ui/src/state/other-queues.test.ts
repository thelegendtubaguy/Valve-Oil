import { expect, it, vi } from 'vitest'
import type { QidiBoxSlot } from '../qidi/qidi-box'

vi.mock('./printer', () => ({ client: {}, usePrinter: () => null }))
const { matchOtherSlots, otherSlots, otherTools, otherTypes, parseOtherQueues } = await import('./other-queues')

const RED = { type: 'PLA', name: 'PLA Basic', vendor: 'QIDI', color: '#D32F2F' }
const WHITE = { type: 'PLA', name: 'PLA Matte', vendor: 'QIDI', color: '#F2EFE8' }
const slot = (index: number, f: { type: string; name: string; vendor: string; color: string }, present = true): QidiBoxSlot => ({ index, label: '', present, filamentId: null, type: f.type, name: f.name, vendor: f.vendor, colors: f.color.split(','), gradient: false, minTemp: null, maxTemp: null, boxMaxTemp: null, reading: false })
const metadata = { estimated_time: 3600, filament_type: 'PLA;PLA', filament_colors: ['#ff0000', '#ffffff'], referenced_tools: [0, 1] }
const print = (filaments: object, more = {}) => parseOtherQueues({ printers: [{ id: 'g', prints: [{ id: 'a', file: 'parts/cube.gcode', copies: 2, filaments, metadata, picture: true, ...more }] }] }).g[0]

it('reads each printer’s prints, leaving out what it cannot show', () => {
  expect(print({ 0: RED })).toMatchObject({ id: 'a', file: 'parts/cube.gcode', copies: 2, filaments: { 0: { type: 'PLA', name: 'PLA Basic', vendor: 'QIDI', colors: ['#D32F2F'] } }, picture: true, meta: { filename: 'parts/cube.gcode', estimated_time: 3600 } })
  expect(parseOtherQueues({ printers: [{ id: 'g', prints: [{ id: 'a' }, null, { file: 'x' }] }, { id: 'h' }] })).toEqual({ g: [], h: [] })
  expect(parseOtherQueues(null)).toEqual({})
})

it('has the filaments chosen on the other printer, or the file’s own without any', () => {
  expect(otherTools(print({ 1: RED }))).toEqual({ named: true, tools: [{ tool: 1, type: 'PLA', color: '#D32F2F' }] })
  expect(otherTools(print({ 0: { type: '', name: '', vendor: '', color: '' } })).tools).toEqual([{ tool: 0, type: 'PLA', color: '#ff0000' }])
  expect(otherTools(print({})).tools.map((x) => x.color)).toEqual(['#ff0000', '#ffffff'])
  expect(otherTypes(print({}))).toEqual(['PLA'])
})

it('takes the very filament first, then its type in its color', () => {
  const twin = { ...RED, vendor: 'Elegoo', name: 'PLA' }
  expect(matchOtherSlots(print({ 0: RED }), [slot(0, twin), slot(1, RED)])).toEqual({ 0: 1 })
  expect(matchOtherSlots(print({ 0: RED }), [slot(0, WHITE), slot(1, twin)])).toEqual({ 0: 1 })
  // The first tool doesn't take the slot that is the second one's own.
  expect(matchOtherSlots(print({ 0: twin, 1: RED }), [slot(1, RED)])).toEqual({ 0: null, 1: 1 })
  expect(otherSlots({ tool: 0, type: 'PLA', color: '' }, print({ 0: RED }), [slot(0, WHITE), slot(1, twin), slot(2, RED)]).map((s) => s.index)).toEqual([2, 0, 1])
})

it('takes a spool of several colors only for one with the same ones', () => {
  const twoColors = { ...RED, color: '#D32F2F,#000000' }
  const turned = { ...twoColors, color: '#000000,#D32F2F' }
  expect(matchOtherSlots(print({ 0: RED }), [slot(0, twoColors)])).toEqual({ 0: null })
  expect(matchOtherSlots(print({ 0: twoColors }), [slot(0, RED), slot(1, turned)])).toEqual({ 0: 1 })
})

it('leaves a filament that isn’t loaded to the operator', () => {
  expect(matchOtherSlots(print({ 0: RED, 1: WHITE }), [slot(0, WHITE), slot(1, RED, false), slot(2, { ...RED, type: 'PETG' })])).toEqual({ 0: null, 1: 0 })
  // One that was queued without a Box is matched as any file is, to the nearest color.
  expect(matchOtherSlots(print({}), [slot(0, WHITE), slot(1, RED)])).toEqual({ 0: 1, 1: 0 })
})
