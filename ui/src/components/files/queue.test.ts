import { beforeEach, describe, expect, it, vi } from 'vitest'
import { qidiBoxFileTools } from '../../qidi/qidi-box'
import type { PrintSourceContext } from '../../state/print-sources'

const fake = vi.hoisted(() => ({
  calls: [] as Record<string, unknown>[],
  refuse: (_file: string): boolean => false,
  variables: {} as Record<string, unknown>,
  box: { boxCount: 1, enabled: true, slots: [] as unknown[] },
  metas: {} as Record<string, unknown>,
  rescans: [] as string[],
  rescanned: {} as Record<string, unknown>,
  toasts: [] as string[],
}))
vi.mock('../../state/printer', () => ({
  printer: { get: () => ({ status: { save_variables: { variables: fake.variables } } }) },
  usePrinter: () => undefined,
  client: {
    call: async (_method: string, params: Record<string, unknown>) => {
      if (fake.refuse(String(params.file))) throw new Error('The queue holds 50 prints.')
      fake.calls.push(params)
      return { id: 'new' }
    },
  },
}))
vi.mock('../../state/box', () => ({ sharedBox: () => fake.box, filamentLists: { get: () => ({}) } }))
vi.mock('../../state/files', () => ({
  fetchMeta: async (name: string) => fake.metas[name] ?? null,
  rescanMeta: async (name: string) => {
    fake.rescans.push(name)
    if (!fake.rescanned[name]) throw new Error('not found')
    return fake.rescanned[name]
  },
}))
vi.mock('../toast', () => ({ toast: (text: string) => fake.toasts.push(text) }))

import { boxLeftOn, completeMeta, queueFiles, queueSlots } from './queue'

const slot = (index: number, type: string, color: string) => ({ index, label: '', present: true, name: type, type, vendor: 'QIDI', colors: [color.toUpperCase()], gradient: false })
const pla = (filename: string) => ({ filename, filament_type: 'PLA', filament_colors: ['#000000'], used_extruders: [0] })

beforeEach(() => {
  Object.assign(fake, { calls: [], refuse: () => false, variables: {}, metas: {}, rescans: [], rescanned: {}, toasts: [] })
  fake.box = { boxCount: 1, enabled: true, slots: [slot(0, 'PLA', '#ffffff'), slot(2, 'PLA', '#000000')] }
})

describe('adding files to the queue', () => {
  it('adds each with the slots that match it, none where nothing does', async () => {
    fake.metas = { 'a.gcode': pla('a.gcode'), 'b.gcode': { ...pla('b.gcode'), filament_type: 'PLA;PETG', filament_colors: ['#ffffff', '#ff0000'], used_extruders: [0, 1] } }
    await queueFiles(['a.gcode', 'b.gcode'])
    expect(fake.calls).toEqual([
      { action: 'add', file: 'a.gcode', slots: { 0: 2 }, mesh_profile: null, polar_cooler: null },
      { action: 'add', file: 'b.gcode', slots: { 0: 0, 1: null }, mesh_profile: null, polar_cooler: null },
    ])
    expect(fake.toasts).toEqual(['2 files are in the queue'])
    expect(fake.rescans).toEqual([])
  })

  it('names a file added alone', async () => {
    fake.metas = { 'a.gcode': pla('a.gcode') }
    await queueFiles(['a.gcode'])
    expect(fake.toasts).toEqual(['a is in the queue'])
  })

  it('gives no slots with the Box off', async () => {
    fake.box.enabled = false
    fake.metas = { 'a.gcode': pla('a.gcode') }
    await queueFiles(['a.gcode'])
    expect(fake.calls[0].slots).toEqual({})
  })

  it("rescans a file that doesn't name its tools, once", async () => {
    fake.metas = { 'old.gcode': { ...pla('old.gcode'), used_extruders: undefined, filament_type: 'PLA;PLA', filament_colors: ['#ffffff', '#000000'] } }
    fake.rescanned = { 'old.gcode': { ...pla('old.gcode'), filament_type: 'PLA;PLA', filament_colors: ['#ffffff', '#000000'], used_extruders: [1] } }
    await queueFiles(['old.gcode'])
    expect(fake.calls[0].slots).toEqual({ 1: 2 })
    await queueFiles(['old.gcode'])
    expect(fake.rescans).toEqual(['old.gcode'])
  })

  it('adds a file Moonraker knows nothing about, with its slot still to be chosen', async () => {
    await queueFiles(['unknown.gcode'])
    expect(fake.calls[0].slots).toEqual({ 0: null })
  })

  it('stops where the printer refuses, and says how many were added', async () => {
    fake.metas = { 'a.gcode': pla('a.gcode'), 'b.gcode': pla('b.gcode'), 'c.gcode': pla('c.gcode') }
    fake.refuse = (file) => file === 'b.gcode'
    await expect(queueFiles(['a.gcode', 'b.gcode', 'c.gcode'])).rejects.toThrow('The queue holds 50 prints.')
    expect(fake.calls.map((c) => c.file)).toEqual(['a.gcode'])
    expect(fake.toasts).toEqual(['1 file is in the queue'])
  })
})

describe("a file's details", () => {
  it('stay as they are when the rescan fails, and are not asked for again', async () => {
    const meta = { ...pla('broken.gcode'), used_extruders: [0, 1] }
    expect(await completeMeta('broken.gcode', meta)).toBeNull()
    expect(await completeMeta('broken.gcode', meta)).toBeNull()
    expect(fake.rescans).toEqual(['broken.gcode'])
  })
})

describe('the slots the queue is sent', () => {
  const tools = (used?: number[]) => qidiBoxFileTools({ filament_type: ['PLA', 'PLA'], filament_colors: ['#ffffff', '#000000'], used_extruders: used })
  const context = (changes: Partial<PrintSourceContext>): PrintSourceContext => ({ hasBox: true, enabled: true, fileTools: tools([0, 1]), sources: { 0: 0, 1: null }, ...changes })

  it('name every tool, null for one still to be chosen', () => {
    expect(queueSlots(context({}))).toEqual({ 0: 0, 1: null })
    expect(queueSlots(context({ sources: { 0: 16, 1: 16 } }))).toEqual({ 0: 16, 1: 16 })
  })

  it("leave out filaments a file that doesn't name its tools may not use", () => {
    expect(queueSlots(context({ fileTools: tools() }))).toEqual({ 0: 0 })
    expect(queueSlots(context({ fileTools: tools(), sources: {} }))).toEqual({ 0: null, 1: null })
  })

  it('are none without a Box, or with it off', () => {
    expect(queueSlots(context({ hasBox: false }))).toEqual({})
    expect(queueSlots(context({ enabled: false }))).toEqual({})
  })
})

describe('Use QIDI Box as the operator left it', () => {
  it('is on while a print from the external spool has it off, and off while a runout has it on', () => {
    expect(boxLeftOn({}, true)).toBe(true)
    expect(boxLeftOn({}, false)).toBe(false)
    expect(boxLeftOn({ vo_box_off_for_external_tool: 1 }, false)).toBe(true)
    expect(boxLeftOn({ vo_box_off_for_external_tool: 0 }, false)).toBe(false)
    expect(boxLeftOn({ vo_box_on_for_runout: 1 }, true)).toBe(false)
  })
})
