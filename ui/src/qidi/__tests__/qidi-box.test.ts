import { describe, it, expect } from 'vitest'
import { matchQidiBoxSlots, qidiColorNearBackground, parseQidiFilamentDatabase, qidiBoxFileTools, qidiBoxSlots, qidiBoxToolButtons } from '../qidi-box'

const filamentInfo = (index: number, type: string, color: string) => ({
  index,
  filament_id: 'QFA90',
  filament_str: type,
  filament_type: type,
  vendor_str: 'Generic',
  color_rgb_str: [color],
  box_max_temp: 0
})

// One Box, with 1A to 1C loaded.
const ONE_BOX = {
  save_variables: { variables: { box_count: 1 } },
  box_extras: {
    boxes: [{
      filament_info: [
        filamentInfo(0, 'PLA', '#228332'),
        filamentInfo(1, 'PLA', 'ff362d'),
        filamentInfo(2, 'PETG', '#FFFFFF'),
        filamentInfo(3, 'PLA', '#000000')
      ]
    }]
  },
  'box_stepper slot0': { runout_button: 0 },
  'box_stepper slot1': { runout_button: 0 },
  'box_stepper slot2': { runout_button: 0 },
  'box_stepper slot3': { runout_button: 1 }
}

describe('qidiBoxSlots', () => {
  it('reads firmware 01.01.07.01 resolved slot filaments', () => {
    const slots = qidiBoxSlots(ONE_BOX)

    expect(slots.map(slot => [slot.label, slot.present, slot.type, slot.colors.join()])).toStrictEqual([
      ['1A', true, 'PLA', '#228332'],
      ['1B', true, 'PLA', '#FF362D'],
      ['1C', true, 'PETG', '#FFFFFF'],
      ['1D', false, 'PLA', '#000000'],
      ['Ext', true, null, '']
    ])
  })

  it('reads the same filaments from multi_color_controller.box as from box_extras.boxes', () => {
    // Listed out of order, as each entry's index allows, and with what Box 2 reports from a tag.
    const boxes = [
      { filament_info: [filamentInfo(1, 'PLA', 'ff362d'), filamentInfo(0, 'PLA', '#228332'), filamentInfo(2, 'PETG', '#FFFFFF'), filamentInfo(3, 'PLA', '#000000')] },
      { filament_info: [0, 1, 2, 3].map(i => ({ ...filamentInfo(i, 'ASA', '#E5007E'), info_from_rfid: 1, min_temp: 240, max_temp: 280, box_max_temp: 45 })) }
    ]
    // As QIDI's controller flattens box_extras' status into its box object.
    const flat = Object.fromEntries(boxes.flatMap((box, b) => box.filament_info.flatMap((info, i) =>
      Object.entries(info).map(([k, v]) => [`box${b}_filament_info_${i}_${k}`, v]))))
    const status = (extra: Record<string, unknown>) => ({
      save_variables: { variables: { box_count: 2 } },
      ...Object.fromEntries(Array.from({ length: 8 }, (_, i) => [`box_stepper slot${i}`, { runout_button: i % 3 === 0 ? 1 : 0 }])),
      ...extra
    })

    const whole = qidiBoxSlots(status({ box_extras: { boxes } }))
    const fromController = qidiBoxSlots(status({ box_extras: { b_endstop_state: 1 }, multi_color_controller: { box: { b_endstop_state: 1, box0_aht20_temp: 25.8, ...flat } } }))

    expect(fromController).toStrictEqual(whole)
    expect(fromController[1]).toMatchObject({ label: '1B', type: 'PLA', colors: ['#FF362D'] })
    expect(fromController[5]).toMatchObject({ label: '2B', type: 'ASA', minTemp: 240, maxTemp: 280, boxMaxTemp: 45 })

    // A controller update that changes one key gives a new box object, read again.
    const changed = qidiBoxSlots(status({ multi_color_controller: { box: { ...flat, box0_filament_info_0_filament_type: 'PETG' } } }))
    expect(changed[1].type).toBe('PETG')
    expect(changed[0].type).toBe('PLA')
  })

  it('keeps the filament ID earlier firmware saves, and gives no color for a color ID', () => {
    const slot = (color: unknown) => qidiBoxSlots({
      save_variables: { variables: { box_count: 1, filament_slot0: 18, color_slot0: color, vendor_slot0: 0 } },
      'box_stepper slot0': { runout_button: 0 }
    })[0]

    expect(slot(2)).toMatchObject({ present: true, filamentId: '18', name: null, type: null, vendor: null, colors: [], boxMaxTemp: null })
    expect(slot('123456').colors).toEqual([])
    expect(slot('#060606').colors).toEqual(['#060606'])
  })

  it('has every color of a spool, which blend only while they are the ones saved as blending', () => {
    const slot = (colors: unknown, blended?: unknown) => qidiBoxSlots({
      save_variables: { variables: { box_count: 1, filament_slot0: 'QFZ27', color_slot0: colors, vo_gradient_slot0: blended } },
      'box_stepper slot0': { runout_button: 0 }
    })[0]
    const three = ['000000', 'A34342', 'FFFFFF']

    expect(slot(three)).toMatchObject({ colors: ['#000000', '#A34342', '#FFFFFF'], gradient: false })
    expect(slot(three, three).gradient).toBe(true)
    // A tag read since gave the slot other colors.
    expect(slot(['000000', 'A34342'], three).gradient).toBe(false)
    expect(slot(['000000'], ['000000']).gradient).toBe(false)
  })
})

describe('matchQidiBoxSlots', () => {
  const slots = qidiBoxSlots(ONE_BOX)

  it('gives each tool the nearest-colored unused loaded slot of its type', () => {
    expect(matchQidiBoxSlots([
      { tool: 0, type: 'PLA', color: '#FF0000' },
      { tool: 1, type: 'pla', color: '#FF0000' },
      { tool: 2, type: 'PETG', color: '#000000' }
    ], slots)).toStrictEqual({ 0: 1, 1: 0, 2: 2 })
  })

  it('goes by the nearest of a spool\'s colors, and takes a spool of one color before a spool of several', () => {
    const two = { ...slots[0], index: 0, type: 'PLA', colors: ['#000000', '#A34342'] }
    const black = { ...slots[1], index: 1, type: 'PLA', colors: ['#000000'] }
    expect(matchQidiBoxSlots([{ tool: 0, type: 'PLA', color: '#000000' }], [two, black])).toStrictEqual({ 0: 1 })
    expect(matchQidiBoxSlots([{ tool: 0, type: 'PLA', color: '#A34342' }], [black, two])).toStrictEqual({ 0: 0 })
  })

  it('leaves a tool unassigned when no unused slot of its type is loaded', () => {
    expect(matchQidiBoxSlots([
      { tool: 0, type: 'PETG', color: '#FFFFFF' },
      { tool: 1, type: 'PETG', color: '#FFFFFF' },
      { tool: 2, type: 'ABS', color: '#FFFFFF' }
    ], slots)).toStrictEqual({ 0: 2, 1: null, 2: null })
  })
})

describe('qidiBoxFileTools', () => {
  const project = {
    preset_colours: ['#111111', '#222222', '#333333'],
    filament_type: ['PLA', 'PETG', 'PLA']
  }

  it('lists the tools the file names once each, with their filament', () => {
    expect(qidiBoxFileTools({ ...project, used_extruders: [2, 0, 2] })).toStrictEqual({
      tools: [
        { tool: 2, type: 'PLA', color: '#333333' },
        { tool: 0, type: 'PLA', color: '#111111' }
      ],
      named: true
    })
  })

  it('lists every project filament when the file names no tools', () => {
    expect(qidiBoxFileTools({ ...project, used_extruders: [] })).toStrictEqual({
      tools: [
        { tool: 0, type: 'PLA', color: '#111111' },
        { tool: 1, type: 'PETG', color: '#222222' },
        { tool: 2, type: 'PLA', color: '#333333' }
      ],
      named: false
    })
  })

  it('lists T0 for a file with no filament information', () => {
    expect(qidiBoxFileTools({})).toStrictEqual({
      tools: [{ tool: 0, type: '', color: '' }],
      named: false
    })
  })
})

describe('parseQidiFilamentDatabase', () => {
  it('lists firmware filaments with QF IDs', () => {
    expect(parseQidiFilamentDatabase({
      'QIDI PLA Basic': { type: 'PLA', filament_id: 'QFA00', filament_vendor: 'QIDI' },
      'Bambu PETG': { type: 'PETG', filament_id: 'QFL31', filament_vendor: 'Bambu' },
      Broken: { type: 'PLA', filament_id: 7 }
    })).toStrictEqual([
      { id: 'QFA00', name: 'QIDI PLA Basic', type: 'PLA', vendor: 'QIDI' },
      { id: 'QFL31', name: 'Bambu PETG', type: 'PETG', vendor: 'Bambu' }
    ])
  })
})

describe('qidiBoxToolButtons', () => {
  const slots = qidiBoxSlots(ONE_BOX)

  it('lists only tools mapped to a connected Box slot', () => {
    // One Box: T4 maps to the external spool, T5 past the Box, and T6 shares 1B.
    const buttons = qidiBoxToolButtons({ 0: 0, 1: 1, 2: 2, 3: 3, 4: 16, 5: 6, 6: 1 }, slots, null, null)

    expect(buttons.map(button => [button.tool, button.slot.label])).toStrictEqual([
      [0, '1A'], [1, '1B'], [2, '1C'], [3, '1D'], [6, '1B']
    ])
  })

  it('marks the selected tool feeding the extruder active', () => {
    const active = (current: number | null) => qidiBoxToolButtons({ 0: 0, 1: 1, 6: 1 }, slots, 1, current)
      .filter(button => button.active)
      .map(button => button.tool)

    expect(active(6)).toStrictEqual([6])
    // A selected tool mapped elsewhere leaves every tool on the loaded slot active.
    expect(active(0)).toStrictEqual([1, 6])
    expect(qidiBoxToolButtons({ 0: 0, 1: 1 }, slots, null, 1).some(button => button.active)).toBe(false)
  })
})

describe('qidiColorNearBackground', () => {
  it.each([
    ['#1F1F1F', true, true],
    ['#1F1F1F', false, false],
    ['#F2F2F2', false, true],
    ['#F2F2F2', true, false],
    ['#FF362D', true, false],
    [null, true, false]
  ])('%s on dark=%s is %s', (color, dark, expected) => {
    expect(qidiColorNearBackground(color, dark)).toBe(expected)
  })
})
