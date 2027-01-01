import { describe, it, expect } from 'vitest'
import { qidiBoxSlots } from '../qidi-box'
import {
  qidiBoxExternalAtToolhead,
  qidiBoxHubSlot,
  qidiBoxLastError,
  qidiBoxLoadedSlot,
  qidiBoxStranded,
  qidiBoxStrandedRecovery,
  qidiBoxTask,
  qidiBoxTaskText,
  qidiBoxWarnings
} from '../qidi-box-task'

// A Max 4 with one Box, slot 1B at its inlet, during a Box flow.
const printer = (overrides: {
  task?: Record<string, unknown>,
  activeSlot?: number,
  unloadingSlot?: number,
  lastLoadSlot?: string,
  hubSlot?: string,
  slotSync?: string,
  target?: number,
  hub?: number,
  toolhead?: boolean,
  printState?: string,
  inlets?: number[]
} = {}) => ({
  save_variables: {
    variables: {
      box_count: 1,
      last_load_slot: overrides.lastLoadSlot ?? 'slot16',
      vo_box_hub_slot: overrides.hubSlot ?? '',
      slot_sync: overrides.slotSync ?? 'slot-1'
    }
  },
  vo_box_motion: {
    task: {
      flow_id: null,
      current_queue: [],
      current_step: null,
      is_paused: false,
      active_slot: overrides.activeSlot ?? null,
      unloading_slot: overrides.unloadingSlot ?? null,
      wipe_started: false,
      error: null,
      ...overrides.task
    }
  },
  multi_color_controller: {
    box: { b_endstop_state: overrides.hub ?? 1 }
  },
  extruder: { target: overrides.target ?? 0 },
  print_stats: { state: overrides.printState ?? 'standby' },
  'filament_switch_sensor filament_switch_sensor': { filament_detected: overrides.toolhead ?? false },
  ...Object.fromEntries([0, 1, 2, 3].map(index => [
    `box_stepper slot${index}`,
    { runout_button: (overrides.inlets ?? [1]).includes(index) ? 0 : 1 }
  ]))
})

const taskText = (state: ReturnType<typeof printer>) => qidiBoxTaskText(state)

describe('qidiBoxTask', () => {
  it('is idle with no flow running or paused', () => {
    expect(qidiBoxTask(printer())).toBeNull()
  })

  it('is idle without Valve Oil\'s Box motion', () => {
    expect(qidiBoxTask({ multi_color_controller: { task: { current_queue: ['BOX_LOAD'], current_step: 'BOX_LOAD' } } })).toBeNull()
  })

  it('reports the running step', () => {
    expect(qidiBoxTask(printer({ task: { current_queue: ['BOX_HEAT', 'BOX_LOAD'], current_step: 'BOX_HEAT' } })))
      .toEqual({ step: 'BOX_HEAT', paused: false })
  })

  it('reports a step that failed and paused the flow', () => {
    expect(qidiBoxTask(printer({ task: { current_queue: ['BOX_LOAD'], current_step: 'BOX_LOAD', is_paused: true } })))
      .toEqual({ step: 'BOX_LOAD', paused: true })
  })
})

describe('qidiBoxTaskText', () => {
  const running = (step: string, overrides: Parameters<typeof printer>[0] = {}) =>
    taskText(printer({ task: { current_queue: [step], current_step: step }, ...overrides }))

  it('names the slot and nozzle target while heating for a Box load', () => {
    expect(running('BOX_HEAT', { activeSlot: 1, target: 239.6 }))
      .toEqual({ key: 'heat_temp_slot', params: { temp: 240, slot: '1B' } })
  })

  it('leaves out a nozzle target that is off', () => {
    expect(running('BOX_HEAT', { activeSlot: 5 })).toEqual({ key: 'heat_slot', params: { slot: '2B' } })
  })

  it('names the slot being loaded', () => {
    expect(running('BOX_LOAD', { activeSlot: 1, unloadingSlot: 2 })).toEqual({ key: 'load_slot', params: { slot: '1B' } })
  })

  it('names the loaded slot while unloading it for another slot', () => {
    expect(running('BOX_UNLOAD', { activeSlot: 1, unloadingSlot: 2 })).toEqual({ key: 'unload_slot', params: { slot: '1C' } })
  })

  it('names the target slot while unloading when no Box slot was loaded', () => {
    expect(running('BOX_UNLOAD', { activeSlot: 1 })).toEqual({ key: 'unload_slot', params: { slot: '1B' } })
  })

  it('names the external spool for its steps', () => {
    expect(running('EXT_HEAT', { target: 220 })).toEqual({ key: 'heat_temp_external', params: { temp: 220 } })
    expect(running('EXT_LOAD')).toEqual({ key: 'load_external', params: {} })
    expect(running('EXT_BITE')).toEqual({ key: 'bite', params: {} })
  })

  it.each(['BOX_CUT', 'EXT_CUT'])('describes %s without a slot', step => {
    expect(running(step, { activeSlot: 1 })).toEqual({ key: 'cut', params: {} })
  })

  it('shows the wipe step purging until the chute wipe starts', () => {
    const wipeStep = (wipeStarted: boolean, paused = false, step = 'BOX_WIPE') =>
      taskText(printer({ task: { current_queue: [step], current_step: step, is_paused: paused, wipe_started: wipeStarted }, activeSlot: 1 }))
    expect(wipeStep(false)).toEqual({ key: 'purge', params: {} })
    expect(wipeStep(true)).toEqual({ key: 'wipe', params: {} })
    expect(wipeStep(false, true)).toEqual({ key: 'wipe', params: {} })
    expect(wipeStep(false, false, 'EXT_WIPE')).toEqual({ key: 'purge', params: {} })
    expect(wipeStep(true, false, 'EXT_WIPE')).toEqual({ key: 'wipe', params: {} })
  })

  it('names no slot for the external spool\'s number in a Box step', () => {
    expect(running('BOX_LOAD', { activeSlot: 16 })).toEqual({ key: 'load', params: {} })
  })

  it('falls back to generic text without a target slot', () => {
    expect(running('BOX_LOAD')).toEqual({ key: 'load', params: {} })
    expect(running('BOX_EJECT')).toEqual({ key: 'eject', params: {} })
  })

  it('falls back to working text for an unknown step', () => {
    expect(running('BOX_FUTURE_STEP', { activeSlot: 1 })).toEqual({ key: 'working', params: {} })
  })

  it('describes a failed step the same way', () => {
    expect(taskText(printer({ task: { current_queue: ['BOX_LOAD'], current_step: 'BOX_LOAD', is_paused: true }, activeSlot: 1 })))
      .toEqual({ key: 'load_slot', params: { slot: '1B' } })
  })

  it('has no text while idle', () => {
    expect(taskText(printer())).toBeNull()
  })
})

describe('qidiBoxLastError', () => {
  const failed = (error: unknown) => printer({ task: { current_queue: ['BOX_LOAD'], current_step: 'BOX_LOAD', is_paused: true, error } })

  it('reads the flow\'s error code and message', () => {
    expect(qidiBoxLastError(failed({ code: 'QDE_004_006', message: 'Extruder loading failure.' })))
      .toEqual({ code: 'QDE_004_006', message: 'Extruder loading failure.' })
  })

  it('reads an error a step raised, which has no code', () => {
    expect(qidiBoxLastError(failed({ code: null, message: 'Error during homing e_endstop: Communication timeout during homing' })))
      .toEqual({ code: null, message: 'Error during homing e_endstop: Communication timeout during homing' })
  })

  it('has none without an error or a message', () => {
    expect(qidiBoxLastError(failed(null))).toBeNull()
    expect(qidiBoxLastError(failed({ code: 'QDE_004_006', message: '' }))).toBeNull()
    expect(qidiBoxLastError({})).toBeNull()
  })
})

describe('qidiBoxWarnings', () => {
  it('lists QIDI\'s Box warnings once each', () => {
    expect(qidiBoxWarnings(['Code:QDE_002_001; Message:Box heater fault.', 'Humidity sensor', 'Humidity sensor', ''])).toEqual([
      'Box heater fault. (QDE_002_001)',
      'Humidity sensor'
    ])
    expect(qidiBoxWarnings(undefined)).toEqual([])
  })
})

describe('qidiBoxStranded', () => {
  it('is stranded with filament at the hub but not the toolhead', () => {
    expect(qidiBoxStranded(printer({ hub: 0 }))).toBe(true)
  })

  it.each([
    ['the hub is empty', { hub: 1 }],
    ['the toolhead sees filament', { hub: 0, toolhead: true }],
    ['printing', { hub: 0, printState: 'printing' }],
    ['a print is paused', { hub: 0, printState: 'paused' }]
  ])('is not stranded when %s', (_, overrides) => {
    expect(qidiBoxStranded(printer(overrides))).toBe(false)
  })
})

describe('qidiBoxExternalAtToolhead', () => {
  it('reads filament at the toolhead with the hub clear as the external spool\'s, whatever QIDI last loaded', () => {
    expect(qidiBoxExternalAtToolhead(printer({ hub: 1, toolhead: true, lastLoadSlot: 'slot1' }))).toBe(true)
  })

  it.each([
    ['filament is at the hub', { hub: 0, toolhead: true }],
    ['the toolhead sees nothing', { hub: 1, toolhead: false }],
    ['printing', { hub: 1, toolhead: true, printState: 'printing' }],
    ['a print is paused', { hub: 1, toolhead: true, printState: 'paused' }]
  ])('doesn\'t when %s', (_, overrides) => {
    expect(qidiBoxExternalAtToolhead(printer(overrides))).toBe(false)
  })
})

describe('qidiBoxStrandedRecovery', () => {
  it('allows Unload and Eject with no flow, or with a failed flow paused', () => {
    expect(qidiBoxStrandedRecovery(printer({ hub: 0 }))).toBe(true)
    expect(qidiBoxStrandedRecovery(printer({ hub: 0, task: { current_queue: ['BOX_LOAD'], current_step: 'BOX_LOAD', is_paused: true } }))).toBe(true)
  })

  it('blocks them while a flow runs, as during a normal load', () => {
    expect(qidiBoxStrandedRecovery(printer({ hub: 0, task: { current_queue: ['BOX_LOAD'], current_step: 'BOX_LOAD' } }))).toBe(false)
  })

  it('blocks them while Valve Oil moves a slot outside a flow', () => {
    expect(qidiBoxStrandedRecovery({ ...printer({ hub: 0 }), vo_box_motion: { task: {}, busy: true } })).toBe(false)
  })

  it('blocks them while the filament at the hub is the external spool\'s', () => {
    expect(qidiBoxStrandedRecovery(printer({ hub: 0, hubSlot: 'slot16' }))).toBe(false)
  })

  it('blocks them during a paused print', () => {
    expect(qidiBoxStrandedRecovery(printer({ hub: 0, printState: 'paused', task: { current_step: 'BOX_LOAD', is_paused: true } }))).toBe(false)
  })
})

describe('qidiBoxHubSlot', () => {
  const hubSlot = (overrides: Parameters<typeof printer>[0]) => {
    const state = printer({ hub: 0, ...overrides })

    return qidiBoxHubSlot(state, qidiBoxSlots(state))
  }

  it('takes the slot recorded at the hub or the last-loaded slot while its inlet has filament', () => {
    expect(hubSlot({ hubSlot: 'slot1', lastLoadSlot: 'slot1', inlets: [1, 2] })).toBe(1)
    expect(hubSlot({ lastLoadSlot: 'slot2', inlets: [1, 2] })).toBe(2)
    expect(hubSlot({ hubSlot: 'slot1', lastLoadSlot: 'slot2', inlets: [2, 3] })).toBe(2)
  })

  it('can\'t tell two different named slots apart', () => {
    expect(hubSlot({ hubSlot: 'slot1', lastLoadSlot: 'slot2', inlets: [1, 2] })).toBeNull()
  })

  it('falls back to the only slot with filament at its inlet', () => {
    expect(hubSlot({ inlets: [3] })).toBe(3)
    expect(hubSlot({ inlets: [1, 3] })).toBeNull()
  })
})

describe('qidiBoxLoadedSlot', () => {
  const loadedSlot = (overrides: Parameters<typeof printer>[0]) => {
    const state = printer(overrides)

    return qidiBoxLoadedSlot(state, qidiBoxSlots(state))
  }

  it('takes the Box slot synced to the extruder', () => {
    expect(loadedSlot({ slotSync: 'slot1', hub: 0, toolhead: true })).toBe(1)
  })

  it('takes the slot at the hub when no slot is synced and the toolhead sees filament, as while printing', () => {
    expect(loadedSlot({ hub: 0, toolhead: true, lastLoadSlot: 'slot1' })).toBe(1)
    expect(loadedSlot({ hub: 0, toolhead: true, inlets: [1, 2] })).toBeNull()
  })

  it('takes the external spool when the toolhead sees filament that isn\'t at the hub', () => {
    expect(loadedSlot({ hub: 1, toolhead: true, lastLoadSlot: 'slot1' })).toBe(16)
  })

  it('takes the external spool when its load recorded that its filament went through the hub', () => {
    for (const inlets of [[1], [1, 2]]) {
      expect(loadedSlot({ hub: 0, toolhead: true, hubSlot: 'slot16', inlets })).toBe(16)
      const state = printer({ hub: 0, toolhead: true, hubSlot: 'slot16', inlets })
      expect(qidiBoxExternalAtToolhead(state)).toBe(true)
      expect(qidiBoxHubSlot(state, qidiBoxSlots(state))).toBeNull()
    }
  })

  it('has nothing loaded with the toolhead empty', () => {
    expect(loadedSlot({ hub: 0, lastLoadSlot: 'slot1' })).toBeNull()
    expect(loadedSlot({ hub: 1 })).toBeNull()
  })
})
