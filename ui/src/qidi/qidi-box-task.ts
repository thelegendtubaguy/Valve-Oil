// Ported from the Valve Oil Fluidd fork (GPL-3.0), src/util/qidi-box-task.ts at
// github.com/thelegendtubaguy/fluidd qidi@6405679. Valve Oil UI is now its source.
import { QIDI_BOX_EXTERNAL_SLOT, qidiBoxSlotLabel, qidiBoxSlotNumber, type QidiBoxSlot } from './qidi-box'
import { num, record } from '../lib/json'
import type { Status } from '../state/printer'

// Valve Oil's Box flows (vo_box_motion.task) run a queue of steps with QIDI's step names. A failed step leaves the
// task paused on it until FLOW_RETRY reruns it or FLOW_STOP ends the flow.

export interface QidiBoxTask {
  step: string | null;
  paused: boolean;
}

// What a step is doing, as an app.qidi_box.step key and its parameters.
export interface QidiBoxStepText {
  key: string;
  params: Record<string, string | number>;
}

// The text for a step the card doesn't know.
export const QIDI_BOX_STEP_UNKNOWN = 'working'

// code is null for an error without a QIDI code.
export interface QidiBoxError {
  code: string | null;
  message: string;
}

// The slot whose filament a step moves: BOX_ steps act on a Box slot, EXT_ steps on the external spool.
// BOX_CUT and BOX_WIPE act on whatever is at the toolhead, so their text names no slot.
const STEPS: Record<string, { action: string, slot: 'active' | 'unloading' | 'external' | null }> = {
  BOX_HEAT: { action: 'heat', slot: 'active' },
  BOX_CUT: { action: 'cut', slot: null },
  BOX_UNLOAD: { action: 'unload', slot: 'unloading' },
  BOX_LOAD: { action: 'load', slot: 'active' },
  BOX_WIPE: { action: 'wipe', slot: null },
  BOX_EJECT: { action: 'eject', slot: 'active' },
  BOX_PURGE: { action: 'purge_rest', slot: null },
  EXT_HEAT: { action: 'heat', slot: 'external' },
  EXT_CUT: { action: 'cut', slot: null },
  EXT_UNLOAD: { action: 'unload', slot: 'external' },
  EXT_BITE: { action: 'bite', slot: null },
  EXT_LOAD: { action: 'load', slot: 'external' },
  EXT_WIPE: { action: 'wipe', slot: null }
}

// Steps whose text can name their slot, and the heat step, which can also give the nozzle target.
const SLOT_ACTIONS = ['heat', 'unload', 'load', 'eject']

// A saved Box slot ('slotN'), leaving out the external spool.
const boxSlot = (value: unknown): number | null => {
  const slot = qidiBoxSlotNumber(value)

  return slot != null && slot !== QIDI_BOX_EXTERNAL_SLOT ? slot : null
}

// The task's slots are QIDI's slot numbers, 16 for the external spool, which a Box step's text doesn't name.
const taskBoxSlot = (value: unknown): number | null => {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 && value < QIDI_BOX_EXTERNAL_SLOT ? value : null
}

const flowTask = (printer: Status): Record<string, unknown> => record(printer.vo_box_motion?.task)

// Valve Oil moves a slot outside a flow: the insert grab, a hub run and park, a tag read, a jog, a spool turn, or a
// spare-slot eject.
export const qidiBoxSlotMoving = (printer: Status): boolean => printer.vo_box_motion?.busy === true

// Between TOOL_CHANGE_START and TOOL_CHANGE_END.
export const qidiBoxToolChange = (printer: Status): boolean => printer.vo_box_motion?.tool_change === true

// With no flow running or paused, current_queue is empty, current_step null, and is_paused false.
export const qidiBoxTask = (printer: Status): QidiBoxTask | null => {
  const task = flowTask(printer)
  const queued = Array.isArray(task.current_queue) && task.current_queue.length > 0

  if (!(queued || task.current_step || task.is_paused)) return null

  return {
    step: typeof task.current_step === 'string' && task.current_step !== '' ? task.current_step : null,
    paused: task.is_paused === true
  }
}

// active_slot is the flow's target slot. A load with another slot's filament at the hub first unloads that slot,
// unloading_slot.
export const qidiBoxStepSlot = (printer: Status, step: string | null): number | null => {
  const kind = step != null ? STEPS[step]?.slot : null
  const task = flowTask(printer)

  switch (kind) {
    case 'external':
      return QIDI_BOX_EXTERNAL_SLOT
    case 'unloading':
      return taskBoxSlot(task.unloading_slot) ?? taskBoxSlot(task.active_slot)
    case 'active':
      return taskBoxSlot(task.active_slot)
    default:
      return null
  }
}

export const qidiBoxStepText = (step: string | null, slot: string | null, temp: number | null): QidiBoxStepText => {
  const action = step != null ? STEPS[step]?.action : null

  if (action == null) return { key: QIDI_BOX_STEP_UNKNOWN, params: {} }
  if (!SLOT_ACTIONS.includes(action)) return { key: action, params: {} }

  const params: Record<string, string | number> = {}
  let key = action

  if (action === 'heat' && temp != null) {
    key += '_temp'
    params.temp = temp
  }

  if (step?.startsWith('EXT_')) {
    key += '_external'
  } else if (slot != null) {
    key += '_slot'
    params.slot = slot
  }

  return { key, params }
}

// The running or failed step's text, naming its slot and, while heating, the nozzle target.
export const qidiBoxTaskText = (printer: Status): QidiBoxStepText | null => {
  const task = qidiBoxTask(printer)

  if (task == null) return null

  const slot = qidiBoxStepSlot(printer, task.step)
  const label = slot != null ? qidiBoxSlotLabel(slot) : null
  const target = Number(printer.extruder?.target)
  const text = qidiBoxStepText(task.step, label, Number.isFinite(target) && target > 0 ? Math.round(target) : null)

  // Valve Oil's purge of a slot that ran out counts what came out.
  if (text.key === 'purge_rest') text.params.mm = num(flowTask(printer).purged) ?? 0

  // The wipe step purges at the chute before it wipes, and wipe_started says when the first chute wipe starts.
  if (text.key === 'wipe' && !task.paused && flowTask(printer).wipe_started === false) return { key: 'purge', params: {} }

  return text
}

const ERROR = /Code:\s*(QDE_\d+_\d+)\s*;\s*Message:(.*)$/

const parseError = (line: string): QidiBoxError | null => {
  const match = ERROR.exec(line.replace(/<br \/>/g, ' ').trim())

  return match ? { code: match[1], message: match[2].trim() } : null
}

const taskError = (error: unknown): QidiBoxError | null => {
  if (error == null || typeof error !== 'object') return null

  const { code, message } = error as Record<string, unknown>
  const text = typeof message === 'string' ? message.trim() : ''

  return text ? { code: typeof code === 'string' && code !== '' ? code : null, message: text } : null
}

// The last flow error, kept until the next flow starts. code is QIDI's QDE_004_* code, or null for an error a step
// raised, such as a Box motor's communication timeout.
export const qidiBoxLastError = (printer: Status): QidiBoxError | null => taskError(flowTask(printer).error)

// Why the Box paused the print, or keeps it paused, with no failed step to retry. Resuming the print tries again.
export const qidiBoxPauseError = (printer: Status): QidiBoxError | null => {
  if (printer.print_stats?.state !== 'paused' || qidiBoxTask(printer) != null) return null

  return taskError(flowTask(printer).pause_error)
}

export const qidiBoxErrorText = (error: QidiBoxError): string => error.code ? `${error.message} (${error.code})` : error.message

// multi_color_controller.box_warning_info lists QIDI's Box heater and sensor warnings.
export const qidiBoxWarnings = (value: unknown): string[] => {
  if (!Array.isArray(value)) return []

  const warnings = value.flatMap(warning => {
    if (warning == null || warning === '') return []
    if (typeof warning === 'string') {
      const error = parseError(warning)

      return [error ? `${error.message} (${error.code})` : warning]
    }
    if (typeof warning === 'object') {
      const { message, msg, code } = warning
      const text = message ?? msg

      if (text != null) return [code != null ? `${text} (${code})` : String(text)]
    }

    return [JSON.stringify(warning)]
  })

  return [...new Set(warnings)]
}

const printActive = (printer: Status): boolean => {
  const state = printer.print_stats?.state
  return state === 'printing' || state === 'paused'
}

export const qidiBoxHubSensor = (printer: Status): number | null => {
  return num(printer.box_extras?.b_endstop_state) ?? num(record(printer.multi_color_controller?.box).b_endstop_state)
}

// The external spool's filament went in through the Box hub, as its load recorded in vo_box_hub_slot. It's then the
// external spool's filament that the hub sensor sees, not a Box slot's.
export const qidiBoxExternalAtHub = (printer: Status): boolean => {
  return qidiBoxHubSensor(printer) === 0 &&
    qidiBoxSlotNumber(record(printer.save_variables?.variables).vo_box_hub_slot) === QIDI_BOX_EXTERNAL_SLOT
}

// Filament stopped between the hub and the toolhead, outside a print: the hub sensor sees it and the toolhead
// sensor doesn't. Valve Oil's Unload and Eject then pull back the slot at the hub, even while a failed
// flow is paused.
export const qidiBoxStranded = (printer: Status): boolean => {
  return printer['filament_switch_sensor filament_switch_sensor']?.filament_detected === false &&
    qidiBoxHubSensor(printer) === 0 && !qidiBoxExternalAtHub(printer) &&
    !printActive(printer)
}

// With a Box connected, filament the toolhead sensor detects while the hub has none of a Box slot's can't be one's, so
// it's the external spool's, outside a print. QIDI refuses its unload while it still records a Box slot as loaded;
// Valve Oil's unload of slot 16 records the external spool first.
export const qidiBoxExternalAtToolhead = (printer: Status): boolean => {
  const hub = qidiBoxHubSensor(printer)
  return printer['filament_switch_sensor filament_switch_sensor']?.filament_detected === true &&
    hub != null && (hub !== 0 || qidiBoxExternalAtHub(printer)) &&
    !printActive(printer)
}

// Stranded filament can be unloaded or ejected while no flow runs or a failed flow is paused, unless Valve Oil is
// moving a slot outside a flow.
export const qidiBoxStrandedRecovery = (printer: Status): boolean => {
  const task = qidiBoxTask(printer)

  return !qidiBoxSlotMoving(printer) && (task == null || task.paused) && qidiBoxStranded(printer)
}

// The slot whose filament is at the hub, picked like Valve Oil's Unload and Eject: the slot it recorded
// at the hub or the last-loaded slot, each only while its inlet has filament, then the only slot with filament at
// its inlet. Two different named slots can't be told apart.
export const qidiBoxHubSlot = (printer: Status, slots: Pick<QidiBoxSlot, 'index' | 'present'>[]): number | null => {
  if (qidiBoxExternalAtHub(printer)) return null

  const variables = record(printer.save_variables?.variables)
  const present = slots.filter(slot => slot.index !== QIDI_BOX_EXTERNAL_SLOT && slot.present).map(slot => slot.index)
  const named = [...new Set([boxSlot(variables.vo_box_hub_slot), boxSlot(variables.last_load_slot)])]
    .filter((slot): slot is number => slot != null && present.includes(slot))

  if (named.length) return named.length === 1 ? named[0] : null

  return present.length === 1 ? present[0] : null
}

// The slot feeding the extruder. QIDI's slot_sync names the Box slot synced to the extruder, but QIDI leaves it at
// 'slot-1' while a Box slot is printing or unloading. With no slot synced and filament at the toolhead, filament at
// the hub is the Box slot's, picked as for the hub; otherwise, or with its own at the hub, it's the external spool's.
export const qidiBoxLoadedSlot = (printer: Status, slots: Pick<QidiBoxSlot, 'index' | 'present'>[]): number | null => {
  const sync = record(printer.save_variables?.variables).slot_sync
  const slot = qidiBoxSlotNumber(sync)

  if (slot != null) return slot
  if (sync !== 'slot-1' || printer['filament_switch_sensor filament_switch_sensor']?.filament_detected !== true) return null

  return qidiBoxHubSensor(printer) === 0 && !qidiBoxExternalAtHub(printer) ? qidiBoxHubSlot(printer, slots) : QIDI_BOX_EXTERNAL_SLOT
}
