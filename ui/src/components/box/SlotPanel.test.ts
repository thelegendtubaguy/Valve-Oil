// @vitest-environment happy-dom
import { createElement } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { act, button, click, render } from '../../test/dom'
import type { PrinterState } from '../../state/printer'

const sent = vi.hoisted(() => [] as string[])
// The printer's state, which re-renders what reads it when it changes, as the real store does.
const data = vi.hoisted(() => ({ printer: null as unknown as PrinterState, listeners: new Set<() => void>() }))
vi.mock('../control/common', () => ({ send: (gcode: string) => sent.push(gcode) }))
vi.mock('../../state/printer', async () => {
  const { useSyncExternalStore } = await vi.importActual<typeof import('react')>('react')
  const subscribe = (listener: () => void) => (data.listeners.add(listener), () => data.listeners.delete(listener))
  return { usePrinter: <T,>(select: (s: PrinterState) => T) => select(useSyncExternalStore(subscribe, () => data.printer)) }
})
vi.mock('../../state/box', async () => ({
  ...(await vi.importActual<typeof import('../../state/box-model')>('../../state/box-model')),
  ...(await vi.importActual<typeof import('../../qidi/qidi-box')>('../../qidi/qidi-box')),
}))
vi.mock('./BoxUnits', () => ({ SLOT_SPOOL: 38 }))
vi.mock('./BackupDialog', () => ({ BackupButton: () => null }))
vi.mock('./FilamentDialog', () => ({ FilamentDialog: () => null }))
vi.mock('../spoolman/library-store', () => ({ useSlotSpool: () => null }))

import { deriveBox, slotByIndex } from '../../state/box-model'
import { QIDI_BOX_EXTERNAL_SLOT } from '../../qidi/qidi-box'
import { AskHost } from '../ui'
import { SlotPanel, TangledNotice } from './SlotPanel'

// The panel of the slot at `index` on a printer whose Klipper objects are `status`.
function show(index: number, status: Record<string, unknown>, klippy = 'ready', commands: string[] = []) {
  data.printer = {
    conn: 'open', klippy, objects: [], console: [], commands,
    status: { multi_color_controller: {}, print_stats: { state: 'standby' }, ...status },
  } as unknown as PrinterState
  const box = deriveBox(data.printer, { database: null, databaseError: false })
  return render(createElement(SlotPanel, { box, slot: slotByIndex(box, index)! })).container
}

// 2A (4) and 2B (5) hold filament at their inlets, and Valve Oil marked 2A Tangled.
const panel = (index: number, status: Record<string, unknown> = {}, commands: string[] = []) => show(index, {
  save_variables: { variables: { box_count: 2, enable_box: 1, slot_sync: 'slot-1' } },
  'box_stepper slot4': { runout_button: 0 },
  'box_stepper slot5': { runout_button: 0 },
  vo_box_runout_continue: { mode: 'pause', tangled: [4] },
  ...status,
}, 'ready', commands)

const buttons = (el: Element) => [...el.querySelectorAll('button')].map((b) => b.textContent!.trim()).filter(Boolean)

describe('a slot on a Box left out until it has the Valve Oil Box firmware', () => {
  const warning = { id: 'box_firmware_not_valve_oil_box2', level: 'warning', title: 'Box 2 is left out until it has the Valve Oil Box firmware.', message: '' }
  const labels = (el: Element) => [...el.querySelectorAll('button')].map((b) => b.getAttribute('aria-label') ?? b.textContent!.trim())

  it('offers Eject, and neither Load nor Read RFID', () => {
    expect(labels(panel(5))).toEqual(expect.arrayContaining(['Load', 'Eject', 'Read RFID']))
    const left = labels(panel(5, { vo_printer_warnings: { warnings: [warning] } }))
    expect(left).toContain('Eject')
    expect(left).not.toContain('Load')
    expect(left).not.toContain('Read RFID')
  })
})

describe('a Box slot marked Tangled', () => {
  it('says so and what to do, offers Clear Tangled and Eject, and hides Load', () => {
    const el = panel(4)
    expect([...el.querySelectorAll('*')].map((e) => e.textContent)).toContain('Tangled')
    expect(el.textContent).toContain('Free its filament, then clear Tangled.')
    expect(buttons(el)).toContain('Clear Tangled')
    expect(buttons(el)).toContain('Eject')
    expect(buttons(el)).not.toContain('Load')
  })

  it('leaves a slot not marked as it was', () => {
    const el = panel(5)
    expect(el.textContent).not.toContain('Clear Tangled')
    expect(buttons(el)).toEqual(expect.arrayContaining(['Load', 'Eject']))
  })

  it('clears the mark with VO_BOX_TANGLE_CLEAR, once Klipper is ready', async () => {
    const ready = button(render(createElement(TangledNotice, { slot: 4, ready: true })).container, 'Clear Tangled')!
    expect(ready.disabled).toBe(false)
    await click(ready)
    expect(sent).toEqual(['VO_BOX_TANGLE_CLEAR SLOT=4'])
    expect(button(render(createElement(TangledNotice, { slot: 4, ready: false })).container, 'Clear Tangled')!.disabled).toBe(true)
  })
})

describe("a Box slot's NFC tag", () => {
  const chips = (el: Element) => [...el.querySelectorAll('svg[role="img"]')].map((c) => c.getAttribute('aria-label'))

  it('shows a chip beside the filament and names the tag format under it', () => {
    const el = panel(5, { vo_box_rfid: { slot_tags: { slot5: 'openspool' } } })
    expect(chips(el)).toEqual(['Set from the spool’s tag (OpenSpool)'])
    expect(el.querySelector('svg[role="img"] title')!.textContent).toBe('Set from the spool’s tag (OpenSpool)')
    expect(el.textContent).toContain('Set from the spool’s tag (OpenSpool)')
  })

  it("names a format it doesn't know only as a tag", () => {
    const el = panel(5, { vo_box_rfid: { slot_tags: { slot5: 'smartspool' } } })
    expect(chips(el)).toEqual(['Set from the spool’s tag'])
  })

  it('shows no chip on a slot no tag identified', () => {
    expect(chips(panel(5, { vo_box_rfid: { slot_tags: { slot4: 'qidi' } } }))).toEqual([])
  })
})

describe("the external spool's USB tag reader", () => {
  const READER = 'ACS ACR1552U (072f:2224)'

  // The external spool on a printer without a Box, with the reader's status (none when undefined).
  const external = (tagReader?: unknown, klippy?: string) => show(QIDI_BOX_EXTERNAL_SLOT, {
    save_variables: { variables: { box_count: 0, slot_sync: 'slot16' } },
    ...(tagReader === undefined ? {} : { vo_usb_tag_reader: tagReader }),
  }, klippy)
  const row = (el: Element) => el.querySelector(`[title="${READER}"]`)
  const MESSAGES = ['Tag reader ready', 'Tag read:', 'Tag not recognized', 'Tag ignored during a print', 'Tag moved away too soon']
  const noRow = (el: Element) => {
    expect(el.querySelector('img[src$="valve-tag-mark.svg"]')).toBeNull()
    for (const m of MESSAGES) expect(el.textContent).not.toContain(m)
  }

  it('shows nothing without the object, without a reader, or while Klipper is not ready', () => {
    noRow(external())
    noRow(external({ reader: null, last: null }))
    noRow(external({ reader: '', last: null }))
    noRow(external({ reader: READER, last: null }, 'startup'))
  })

  it.each([
    [null, 'Tag reader ready'],
    [{ result: 'applied', filament: 'Generic PLA', colors: ['FF0000'] }, 'Tag read: Generic PLA'],
    [{ result: 'unrecognized' }, 'Tag not recognized'],
    [{ result: 'printing' }, 'Tag ignored during a print'],
    [{ result: 'incomplete' }, 'Tag moved away too soon'],
  ])('shows the last read %j as "%s", with the mark and the reader named', (last, text) => {
    const el = row(external({ reader: READER, last }))!
    expect(el.textContent).toBe(text)
    expect(el.querySelector('img')!.getAttribute('src')).toMatch(/valve-tag-mark\.svg$/)
    expect(el.querySelector('img')!.getAttribute('alt')).toBe('')
  })

  it('appears when a reader is plugged in and goes when it is unplugged', () => {
    const el = external({ reader: null, last: null })
    const update = (tagReader: unknown) => act(() => {
      data.printer = { ...data.printer, status: { ...data.printer.status, vo_usb_tag_reader: tagReader } } as PrinterState
      data.listeners.forEach((l) => l())
    })
    noRow(el)
    update({ reader: READER, last: null })
    expect(row(el)?.textContent).toBe('Tag reader ready')
    update({ reader: READER, last: { result: 'applied', filament: 'Generic PLA', colors: ['FF0000'] } })
    expect(row(el)?.textContent).toBe('Tag read: Generic PLA')
    update({ reader: null, last: { result: 'applied', filament: 'Generic PLA', colors: ['FF0000'] } })
    noRow(el)
  })
})

describe("a Box slot's jog", () => {
  const jogs = (el: Element) => buttons(el).filter((b) => b === 'Pull back' || b === 'Feed')

  it('feeds toward the toolhead and pulls back toward the spool', async () => {
    sent.length = 0
    const el = panel(5, {}, ['VO_BOX_SLOT_JOG'])
    await click(button(el, 'Feed')!)
    await click(button(el, 'Pull back')!)
    expect(sent).toEqual(['VO_BOX_SLOT_JOG SLOT=5 DISTANCE=10', 'VO_BOX_SLOT_JOG SLOT=5 DISTANCE=-10'])
  })

  it('is hidden while printing, and stays while a print is paused', () => {
    expect(jogs(panel(5, { print_stats: { state: 'printing' } }, ['VO_BOX_SLOT_JOG']))).toEqual([])
    expect(jogs(panel(5, { print_stats: { state: 'paused' } }, ['VO_BOX_SLOT_JOG']))).toEqual(['Pull back', 'Feed'])
  })
})

describe("what was measured of a slot's filament", () => {
  const flows = [{ id: 'QFA01', key: 'QFA01', name: 'Elegoo PLA', flow: 8, least: false, hotend: 'bimetal-0.6' }]
  const hotends = [{ id: 'bimetal-0.6', type: 'bimetal', name: 'Bimetal', size: 0.6, own: false }]
  const measured = (index: number, status: Record<string, unknown> = {}) => panel(index, {
    save_variables: { variables: { box_count: 2, enable_box: 1, slot_sync: 'slot-1', filament_slot5: 'QFA01' } },
    vo_pressure_curve: { supported: true, curves: [], flows, hotend: 'bimetal-0.6', hotends }, ...status,
  })

  it('shows with Clear, which asks and then removes both results', async () => {
    sent.length = 0
    const el = measured(5)
    expect(el.textContent).toContain('8 mm³/s')
    const asked = render(createElement(AskHost)).container
    await click(button(el, 'Clear')!)
    expect(sent).toEqual([])
    expect(document.body.textContent).toContain('Prints with Elegoo PLA on Bimetal 0.6 mm go by the print file until you measure it again.')
    await click([...document.querySelectorAll('.dialog button')].find((b) => b.textContent!.trim() === 'Clear') as HTMLButtonElement)
    expect(sent).toEqual(['VO_PRESSURE_CURVE_REMOVE FILAMENT=QFA01 HOTEND=bimetal-0.6'])
    asked.remove()
  })

  it('has no Clear during a print, while something runs, or for a filament never measured', () => {
    expect(buttons(measured(5, { print_stats: { state: 'paused' } }))).not.toContain('Clear')
    expect(buttons(measured(5, { idle_timeout: { state: 'Printing' } }))).not.toContain('Clear')
    expect(buttons(measured(4))).not.toContain('Clear')
  })
})
