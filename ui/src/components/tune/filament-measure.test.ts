import { describe, expect, it } from 'vitest'
import { editMeasured, measureCommand, measureShown, measureStatus, removeMeasured, resetMeasured } from './filament-measure'

const curve = (key: string, name: string, id: string | null = key) => ({ key, id, name, temp: 245, at: 1798000000, flow: [1, 2], extra: [0.1, 0.2], highest: 2, points: [[1, 0.11], [2, null]] })
const advance = { temp: 245, at: 1798000000, edited: false, curve: { flow: [1, 2], extra: [0.1, 0.2], highest: 2, points: [[1, 0.11]] } }
const flow = (key: string, name: string, id: string | null = key) => ({ key, id, name, temp: 220, at: 1798000100, flow: 22, least: true, steps: [[20, 0.5, 0.52], [22, 0.6, 0.66]] })

describe('measureStatus', () => {
  it('reads a running measurement', () => {
    expect(measureStatus({ supported: true, running: true, kind: 'flow', stage: 'measuring', progress: 0.4, steps: [[4, null, 0.2]], result: null, filament: { id: 'QFA00', name: 'QIDI PLA Basic', temp: 210 }, curves: [], flows: [] })).toEqual({
      supported: true, running: true, kind: 'flow', stage: 'measuring', progress: 0.4, filament: { id: 'QFA00', name: 'QIDI PLA Basic', temp: 210 }, steps: [{ flow: 4, early: null, force: 0.2 }], problem: null, measured: [], all: [],
    })
  })
  it("shows a failed measurement's reason only while its filament is loaded", () => {
    const failed = (id: string) => measureStatus({ supported: true, result: { filament: 'QFA00', kind: 'advance', problem: 'The measurement was stopped' }, filament: { id, name: id, temp: null } }).problem
    expect(failed('QFA00')).toBe('The measurement was stopped')
    expect(failed('QFL20')).toBeNull()
  })
  it("keeps each hotend's results apart, and lists the fitted one's", () => {
    const status = { curves: [{ ...curve('QFA00', 'PLA'), hotend: 'bimetal-0.4' }, { ...curve('QFA00', 'PLA'), hotend: 'bimetal-0.6' }], flows: [{ ...flow('QFA00', 'PLA'), hotend: 'bimetal-0.6' }] }
    const read = (hotend: string) => measureStatus({ ...status, hotend })
    expect(read('bimetal-0.4').measured).toEqual([{ key: 'QFA00', hotend: 'bimetal-0.4', id: 'QFA00', name: 'PLA', advance, flow: null }])
    expect(read('bimetal-0.6').measured.map((m) => [m.hotend, m.flow?.flow])).toEqual([['bimetal-0.6', 22]])
    expect(read('tungsten-0.4').measured).toEqual([])
    expect(read('tungsten-0.4').all).toHaveLength(2)
  })
  it("lists filaments by name with both measurements, and keeps one that's gone from the library so it can be removed", () => {
    const { measured } = measureStatus({ curves: [curve('QFX14', 'Elegoo PETG PRO'), curve('QFX02', 'Bambu ABS', null)], flows: [flow('QFX14', 'Elegoo PETG PRO')] })
    expect(measured).toEqual([
      { key: 'QFX02', hotend: null, id: null, name: 'Bambu ABS', advance, flow: null },
      { key: 'QFX14', hotend: null, id: 'QFX14', name: 'Elegoo PETG PRO', advance, flow: { temp: 220, at: 1798000100, edited: false, flow: 22, least: true, held: 22, steps: [{ flow: 20, early: 0.5, force: 0.52 }, { flow: 22, early: 0.6, force: 0.66 }] } },
    ])
  })
  it('knows what was edited, and what the measurement had found', () => {
    const { measured } = measureStatus({ curves: [{ ...curve('QFA00', 'PLA'), measured: { extra: [0.1, 0.3] } }], flows: [{ ...flow('QFA00', 'PLA'), flow: 15, least: false, measured: { flow: 22, least: true } }] })
    expect(measured[0].advance).toMatchObject({ edited: true, curve: { extra: [0.1, 0.2] } })
    expect(measured[0].flow).toMatchObject({ edited: true, flow: 15, least: false, held: 22 })
  })
  it('reads nothing from a printer without the module', () => {
    expect(measureStatus(undefined)).toMatchObject({ supported: false, running: false, filament: null, measured: [] })
  })
})

it('shows the tab where the printer can measure or has a measurement to remove', () => {
  expect(measureShown(undefined)).toBe(false)
  expect(measureShown({ supported: false, curves: [], flows: [] })).toBe(false)
  expect(measureShown({ supported: true, curves: [], flows: [] })).toBe(true)
  expect(measureShown({ supported: false, curves: [], flows: [flow('QFA00', 'QIDI PLA Basic')] })).toBe(true)
})

it('measures each at the chosen temperature', () => {
  expect(measureCommand('advance', 245)).toBe('VO_PRESSURE_CURVE_CALIBRATE TEMP=245')
  expect(measureCommand('flow', 220)).toBe('VO_MAX_FLOW_CALIBRATE TEMP=220')
})

it('edits either result, and resets both', () => {
  expect(editMeasured({ key: 'QFA00', hotend: null }, { extra: [0.1, 0.25] })).toBe('VO_PRESSURE_CURVE_EDIT FILAMENT=QFA00 EXTRA=0.10000,0.25000')
  expect(editMeasured({ key: 'QFA00', hotend: 'own1' }, { flow: 17.5 })).toBe('VO_PRESSURE_CURVE_EDIT FILAMENT=QFA00 HOTEND=own1 MAX_FLOW=17.5')
  expect(resetMeasured({ key: 'QFA00', hotend: 'bimetal-0.4' })).toBe('VO_PRESSURE_CURVE_EDIT FILAMENT=QFA00 HOTEND=bimetal-0.4 RESET=1')
  expect(removeMeasured({ key: 'QFA00', hotend: 'tungsten-0.6' })).toBe('VO_PRESSURE_CURVE_REMOVE FILAMENT=QFA00 HOTEND=tungsten-0.6')
})
