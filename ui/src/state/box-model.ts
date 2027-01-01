// QIDI Box state and the commands the Box card sends, derived with the logic ported from the Fluidd fork
// (src/qidi/). Nothing here touches Moonraker or the browser, so tests import it directly; box.ts adds the stores and
// hooks and re-exports what the screens use.
import type { PrinterState } from './printer'
import { hasCommand } from './klipper-commands'
import { gcode } from '../components/control/gcode'
import { locale, t, type MessageKey } from '../i18n'
import { BOX_RUNOUT_MODES, type BoxRunoutMode } from './vo-settings'
import { QIDI_BOX_EXTERNAL_SLOT, qidiBoxSlotFilament, qidiBoxSlotLabel, qidiBoxSlotNumber, qidiBoxSlots, qidiBoxToolButtons, type QidiBoxToolButton, type QidiBoxSlot } from '../qidi/qidi-box'
import voPrinterWarnings from '../qidi/vo-printer-warnings'
import type { LibraryFilament } from './filament-library-model'
import { tangledSlots } from './runout'
import { at, num, record } from '../lib/json'
import { qidiBoxExternalAtHub, qidiBoxExternalAtToolhead, qidiBoxHubSensor, qidiBoxHubSlot, qidiBoxErrorText, qidiBoxLastError, qidiBoxPauseError, qidiBoxLoadedSlot, qidiBoxSlotMoving, qidiBoxStrandedRecovery, qidiBoxTask, qidiBoxTaskText, qidiBoxToolChange, qidiBoxWarnings, QIDI_BOX_STEP_UNKNOWN, type QidiBoxStepText, type QidiBoxTask } from '../qidi/qidi-box-task'

/** Valve Oil's filament library as the pickers read it (filament-library.ts's filamentLists store). */
export type Lists = { database: LibraryFilament[] | null; databaseError: boolean }

// ---- derived state ----
/**
 * A Box's climate. endsAt is when Valve Oil's timed heat (vo_box_heat) turns the heater off, in the printer's epoch
 * seconds, or null when the heat holds until it's turned off.
 */
export type BoxClimate = { box: number; humidity: number | null; temperature: number | null; target: number | null; heater: string | null; endsAt: number | null }

/** Valve Oil's spool turning while a Box heats (vo_box_spool_roll): the slot it's turning now. */
export type SpoolRoll = { rolling: string | null }

/** A Box button's command from the press until the printer runs it (box.ts's sendBox). Retry and Stop name no slot. */
export type BoxSent = { action: 'load' | 'unload' | 'eject' | 'purge' | 'cut' | 'retry' | 'stop'; slot?: number }

export type BoxState = {
  boxCount: number
  hasController: boolean
  /** Detection on insertion goes through QIDI's SET_ENABLE_RFID_READ, which also sends it to online RS-485 Boxes. */
  rfidViaController: boolean
  enabled: boolean
  /** What a print does when a Box slot runs out, as vo_box_runout_continue reports it (Settings → Filament and Box). */
  runoutMode: BoxRunoutMode
  slots: QidiBoxSlot[]
  /** Loaded Box slots the print continues between when one runs out, by runoutMode, keyed by slot. */
  runoutGroups: RunoutGroups
  /**
   * Box slots marked Tangled after the Box couldn't feed them (vo_box_runout_continue). Klipper refuses to load one
   * until VO_BOX_TANGLE_CLEAR clears it, and never continues a print from one.
   */
  tangled: number[]
  toolMap: Record<number, number>
  loadedSlot: number | null
  lastLoadSlot: number | null
  hubSensor: number | null
  /** Slot whose filament is at the hub, as drawn on the path. */
  hubSlot: number | null
  /** The filament at the hub is the external spool's, so no Box slot loads until it's pulled out. */
  externalAtHub: boolean
  /** Slot whose filament reaches the toolhead. */
  toolheadSlot: number | null
  toolheadFilament: boolean | null
  /**
   * The Box slot that ran out whose rest is still in the toolhead, outside a print, and whether to ask what to do with
   * it (vo_box_motion's run_out). The Box can't pull it back, so it's purged at the chute.
   */
  runOut: RunOut | null
  /** Filament at the toolhead with the Box hub clear, outside a print: the external spool's. */
  externalAtToolhead: boolean
  task: QidiBoxTask | null
  taskText: string | null
  /** A running step heats the nozzle and Klipper reports its temperature, which Operation shows beside taskText. */
  heatingNozzle: boolean
  warnings: string[]
  busy: boolean
  mappingLocked: boolean
  strandedRecovery: boolean
  strandedSlot: number | null
  climates: BoxClimate[]
  printState: string
  /** Valve Oil's timed heat (vo_box_heat), which turns a Box heater off after a number of hours (BOX_START_DRYING). */
  canTimeHeat: boolean
  canJog: boolean
  /** Valve Oil's slot jog runs: no print printing and no Box task moving; a paused print or a failed Box step waits. */
  jogFree: boolean
  canCut: boolean
  /** Valve Oil can write spool tags (VO_BOX_RFID_WRITE), with the filament library whose IDs tags carry. */
  canWriteTag: boolean
  /** Slots whose filament the Box set from the spool's RFID tag. */
  fromTag: Record<number, boolean>
  /** The format of the NFC tag each slot's spool was read from (vo_box_rfid's slot_tags), keyed by slot with filament. */
  slotTags: Record<number, SlotTagFormat>
  /** Tool names (T0…) mapped to each slot. */
  toolsBySlot: Record<number, string[]>
  /** QIDI defines T0–T15 whatever Boxes are connected, so tool buttons follow the Box instead. */
  managesTools: boolean
  /** The tools T_MANAGER can load, with the active one; empty while the Box is off. */
  toolButtons: QidiBoxToolButton[]
  /** The slot's filament can be edited, from the filament library. */
  canEditFilament: boolean
  /** The filament library couldn't be read, or lists no filaments. */
  filamentDatabaseInvalid: boolean
  flowPaused: boolean
  /**
   * An external-spool load waits for the operator to push filament into the toolhead. QIDI's grip and load steps fail
   * until the toolhead sensor detects filament and retry by themselves, so this isn't a failure.
   */
  waitingForFilament: boolean
  /** The failed step's error, then QIDI's Box warnings. */
  problems: string[]
  /** Why the Box paused the print, or keeps it paused, with no failed step to retry. Only Resume applies. */
  pauseError: string | null
  spoolRoll: SpoolRoll | null
  /**
   * Box slots with filament that a printing print doesn't use, which can be edited and ejected while it prints
   * (vo_box_spare_slots): not in its print_slots, and neither the loaded slot nor the slot at the hub. Empty unless a
   * print is printing, Klipper is ready, and Valve Oil's module and VO_BOX_SLOT_EJECT are there.
   */
  spareSlots: number[]
  /** Spare slots that eject now: not moving or waiting to, with no QIDI Box task and no tool change running. */
  spareEject: number[]
  /**
   * The Boxes in box.cfg that Valve Oil leaves out until they have the Valve Oil Box firmware, as vo_printer_warnings
   * names them. Klipper refuses to load their slots or read or write their tags. Unload and Eject still run.
   */
  needsFirmware: number[]
  /** The command sent from this page that the printer hasn't run yet, which holds the other Box actions back. */
  sent: BoxSent | null
}

/** The printer warning for a Box in box.cfg without the Valve Oil Box firmware (box_motion_feed.py), with its number. */
const NEEDS_FIRMWARE = /^box_firmware_not_valve_oil_box(\d+)$/

const slotList = (v: unknown): number[] | null => (Array.isArray(v) ? v.filter((n): n is number => Number.isInteger(n)) : null)

export function deriveBox(s: PrinterState, lists: Lists): BoxState {
  const st = s.status
  const variables = record(st.save_variables?.variables)
  const boxCount = Math.max(0, Math.min(4, Number(variables.box_count ?? 0) || 0))
  const hasController = st.multi_color_controller != null
  const slots = qidiBoxSlots(st)
  const printState = (st.print_stats?.state ?? 'standby') as string
  const task = qidiBoxTask(st)
  const ready = s.klippy === 'ready'
  const busy = !ready || printState === 'printing' || qidiBoxSlotMoving(st) || task != null
  const detected = st['filament_switch_sensor filament_switch_sensor']?.filament_detected
  const toolheadFilament = typeof detected === 'boolean' ? detected : null
  // With no Box, whatever is at the toolhead came from the external spool.
  const loadedSlot = boxCount === 0 ? (toolheadFilament === true ? QIDI_BOX_EXTERNAL_SLOT : null) : qidiBoxLoadedSlot(st, slots)
  const hubSensor = qidiBoxHubSensor(st)
  const hubPick = qidiBoxHubSlot(st, slots)
  const hubSlot = hubSensor !== 0 ? null : loadedSlot != null && loadedSlot !== QIDI_BOX_EXTERNAL_SLOT ? loadedSlot : hubPick
  // Filament stopped between the hub and the toolhead needs a Box's hub; with none, a hub reading means nothing.
  const strandedRecovery = ready && hasController && boxCount > 0 && qidiBoxStrandedRecovery(st)

  const toolMap: Record<number, number> = {}
  for (let t = 0; t < 16; t++) {
    const slot = qidiBoxSlotNumber(variables[`value_t${t}`])
    if (slot != null) toolMap[t] = slot
  }

  const climates: BoxClimate[] = []
  for (let b = 1; b <= boxCount; b++) {
    const aht = st[`aht20_f heater_box${b}`]
    const heaterName = `heater_generic heater_box${b}`
    const heater = st[heaterName]
    const end = at(st.vo_box_heat?.end_times, b - 1)
    const humidity = num(aht?.humidity)
    climates.push({
      box: b,
      humidity: humidity != null ? Math.round(humidity) : null,
      temperature: num(aht?.temperature) ?? num(heater?.temperature),
      target: num(heater?.target),
      heater: heater ? heaterName : null,
      endsAt: num(end),
    })
  }

  const commands = s.commands
  const flowPaused = task?.paused === true
  const reported: QidiBoxStepText | null = qidiBoxTaskText(st)
  const heatingNozzle = !flowPaused && !!reported?.key.startsWith('heat') && num(st.extruder?.temperature) != null
  // The reading beside a heat step's text gives the target, so the text leaves it out.
  const text = heatingNozzle && reported ? withoutTarget(reported) : reported
  const lastError = flowPaused ? qidiBoxLastError(st) : null
  const pauseError = qidiBoxPauseError(st)
  const warnings = qidiBoxWarnings(st.multi_color_controller?.box_warning_info)
  const toolsBySlot: Record<number, string[]> = {}
  for (const [tool, slot] of Object.entries(toolMap)) (toolsBySlot[slot] ??= []).push(`T${tool}`)
  const enabled = Number(variables.enable_box ?? 0) === 1
  const runoutMode = boxRunoutMode(st.vo_box_runout_continue?.mode)
  const currentTool = Number(variables.extrude_state)
  const roll = st.vo_box_spool_roll
  // Valve Oil's spare slots: what the print uses or may switch to, and what it moves now. The toolhead's slot is
  // always the loaded slot, so leaving that out covers it.
  const spare = st.vo_box_spare_slots
  const printSlots = slotList(spare?.print_slots)
  const spareSlots =
    ready && printState === 'printing' && printSlots != null && hasCommand(commands, 'VO_BOX_SLOT_EJECT')
      ? slots.filter((sl) => sl.index !== QIDI_BOX_EXTERNAL_SLOT && sl.present && !printSlots.includes(sl.index) && sl.index !== loadedSlot && sl.index !== hubSlot).map((sl) => sl.index)
      : []
  const moving = [...(slotList(spare?.moving) ?? []), ...(slotList(spare?.queued) ?? [])]
  const toolChange = qidiBoxToolChange(st)
  const spareEject = task == null && !toolChange ? spareSlots.filter((i) => !moving.includes(i)) : []
  const fromTag: Record<number, boolean> = {}
  for (const slot of slots) {
    const info = qidiBoxSlotFilament(st, slot.index)
    if (slot.present && Number(info?.info_from_rfid) === 1) fromTag[slot.index] = true
  }
  const tagged = slotTags(st.vo_box_rfid)
  const presentTags: Record<number, SlotTagFormat> = {}
  for (const slot of slots) if (slot.present && tagged[slot.index]) presentTags[slot.index] = tagged[slot.index]
  return {
    boxCount,
    hasController,
    // QIDI's SET_ENABLE_RFID_READ saves auto_read_rfid and, without a USB Box, also sends it to the RS-485 Boxes online
    // through box485. Without a [box485] section that path stops Klipper with an internal error, so it needs box485.
    rfidViaController: hasController && hasCommand(commands, 'SET_ENABLE_RFID_READ') && s.objects.includes('box485'),
    enabled,
    runoutMode,
    slots,
    runoutGroups: runoutGroups(slots, runoutMode),
    tangled: tangledSlots(st.vo_box_runout_continue),
    toolMap,
    loadedSlot,
    lastLoadSlot: qidiBoxSlotNumber(variables.last_load_slot),
    hubSensor,
    hubSlot,
    externalAtHub: qidiBoxExternalAtHub(st),
    toolheadSlot: toolheadFilament ? loadedSlot : null,
    toolheadFilament,
    runOut: runOutRest(st),
    externalAtToolhead: qidiBoxExternalAtToolhead(st) && runOutRest(st) == null,
    task,
    taskText: text ? stepText(text, task?.paused ?? false) : null,
    heatingNozzle,
    warnings,
    busy,
    mappingLocked: busy || printState === 'paused',
    strandedRecovery,
    strandedSlot: strandedRecovery ? hubPick : null,
    climates,
    printState,
    canTimeHeat: s.objects.includes('vo_box_heat') && hasCommand(commands, 'BOX_START_DRYING'),
    canJog: hasCommand(commands, 'VO_BOX_SLOT_JOG'),
    jogFree: ready && printState !== 'printing' && !qidiBoxSlotMoving(st) && (task == null || task.paused),
    canCut: hasCommand(commands, 'VO_CUT_FILAMENT'),
    canWriteTag: hasCommand(commands, 'VO_BOX_RFID_WRITE') && hasController && !!lists.database?.length,
    fromTag,
    slotTags: presentTags,
    toolsBySlot,
    managesTools: variables.box_count != null || hasController,
    // T_MANAGER does nothing while the Box is off.
    toolButtons: enabled ? qidiBoxToolButtons(toolMap, slots, loadedSlot, Number.isInteger(currentTool) ? currentTool : null) : [],
    canEditFilament: hasController && !!lists.database?.length,
    filamentDatabaseInvalid: hasController && lists.databaseError,
    flowPaused,
    waitingForFilament: (task?.step === 'EXT_BITE' || task?.step === 'EXT_LOAD') && toolheadFilament === false,
    problems: [...new Set([...(lastError ? [qidiBoxErrorText(lastError)] : []), ...warnings])],
    pauseError: pauseError && qidiBoxErrorText(pauseError),
    spoolRoll: roll ? { rolling: typeof roll.rolling === 'string' ? roll.rolling : null } : null,
    spareSlots,
    spareEject,
    sent: null,
    needsFirmware: ready ? voPrinterWarnings(st.vo_printer_warnings).flatMap((w) => NEEDS_FIRMWARE.exec(w.id)?.[1] ?? []).map(Number) : [],
  }
}

// Every step key qidiBoxStepText gives, each with a whole message for the running and the failed step.
const STEP_KEYS = new Set(['purge_rest', 'heat', 'heat_slot', 'heat_external', 'heat_temp', 'heat_temp_slot', 'heat_temp_external', 'cut', 'purge', 'wipe', 'bite', 'load', 'load_slot', 'load_external', 'unload', 'unload_slot', 'unload_external', 'eject', 'eject_slot', 'working'])

function withoutTarget(s: QidiBoxStepText): QidiBoxStepText {
  const params = { ...s.params }
  delete params.temp
  return { key: s.key.replace('heat_temp', 'heat'), params }
}

function stepText(s: QidiBoxStepText, failed: boolean): string {
  const key = STEP_KEYS.has(s.key) ? s.key : 'working'
  const vars = { slot: String(s.params.slot ?? ''), temp: String(s.params.temp ?? ''), mm: String(s.params.mm ?? '') }
  if (!failed) return t(`box.step.${key}` as MessageKey, vars)
  return s.key === QIDI_BOX_STEP_UNKNOWN ? t('box.step.unknown_failed') : t(`box.step.${key}_failed` as MessageKey, vars)
}

// ---- actions: the commands the Fluidd fork sends ----

/** The loaded Box slot whose feed stopped with no print running, until VO_BOX_FEED_RETRY or a full buffer. */
export const feedStoppedSlot = (st: PrinterState['status']) => num(record(st.vo_box_motion).feed_stopped)

export type RunOut = { slot: number; ask: boolean }

export function runOutRest(st: PrinterState['status']): RunOut | null {
  const { slot, ask } = record(record(st.vo_box_motion).run_out)
  return typeof slot === 'number' && Number.isInteger(slot) ? { slot, ask: ask === true } : null
}

export type SlotActions = { load: boolean; unload: boolean; eject: boolean; rfid: boolean; rfidHint: string | null; edit: boolean; writeTag: boolean; jog: boolean; cut: boolean; purge: boolean; hint: string | null; tangled: boolean; leftOut: boolean }

/**
 * With no Box connected, the external spool loads and unloads through QIDI's controller, as from the touchscreen:
 * LOAD_FILAMENT_CONTROL and UNLOAD_FILAMENT_CONTROL with slot 16.
 */
export const externalSpoolLoads = (box: BoxState) => box.boxCount === 0 && box.hasController

/**
 * With a Box connected, the external spool has Load into an empty toolhead while the Box hub has no slot's filament. QIDI then runs
 * its external-spool load whatever slot it last loaded: it heats, waits for the filament to be pushed into the
 * toolhead, and purges it at the chute.
 */
export const externalSpoolLoadsWithBox = (box: BoxState) =>
  box.boxCount > 0 && box.hasController && box.toolheadFilament === false && box.hubSensor != null && (box.hubSensor !== 0 || box.externalAtHub)

/**
 * With a Box connected, the external spool has Unload, offered for filament at the toolhead while the Box hub is clear
 * or has the external spool's own filament (externalAtToolhead), which can't be the Box's. QIDI refuses that unload when it still records a Box slot as loaded;
 * Valve Oil's vo_box_motion records the external spool first.
 */
export const externalSpoolUnloadsWithBox = (box: BoxState) => box.boxCount > 0 && box.hasController

/**
 * The external spool's filament isn't at the toolhead, as far as the printer can tell. No sensor sees a spool on the
 * external holder, so its saved filament is only what it will be once loaded, and it's shown as not loaded.
 */
export const externalIdle = (box: BoxState, slot: QidiBoxSlot) =>
  slot.index === QIDI_BOX_EXTERNAL_SLOT && box.loadedSlot !== slot.index && box.toolheadFilament != null

/**
 * Which actions the selected slot allows right now, matching the Fluidd fork's QIDI Box card. None that moves filament
 * or reads or writes a tag while a command sent here waits for the printer.
 */
export function slotActions(box: BoxState, slot: QidiBoxSlot): SlotActions {
  const a = fittingActions(box, slot)
  return box.sent ? { ...a, load: false, unload: false, eject: false, rfid: false, edit: false, writeTag: false, jog: false, cut: false, purge: false } : a
}

/** The actions that fit where the slot's filament is, whatever was sent, so a pressed button stays in its place. */
function fittingActions(box: BoxState, slot: QidiBoxSlot): SlotActions {
  const isBox = slot.index !== QIDI_BOX_EXTERNAL_SLOT
  const base = !box.busy && isBox && slot.present
  // Klipper refuses to load a Tangled slot until it's cleared. It unloads and ejects as usual.
  const tangled = isBox && box.tangled.includes(slot.index)
  // A Box without the Valve Oil Box firmware only unloads and ejects.
  const leftOut = isBox && box.needsFirmware.includes(Math.floor(slot.index / 4) + 1)
  // READ_RFID needs a clear Box hub (QDE_004_011). The external spool bypasses it.
  const loadedBox = box.loadedSlot != null && box.loadedSlot < QIDI_BOX_EXTERNAL_SLOT ? box.loadedSlot : null
  const needsUnload = base && !leftOut && box.hasController && (loadedBox != null || box.hubSensor === 0)
  const loaded = loadedBox ?? box.hubSlot
  const atHubLoaded = box.hubSensor === 0 && box.lastLoadSlot === slot.index
  // The external spool loads into an empty toolhead and unloads what the toolhead sensor detects.
  const external = !isBox && !box.busy && externalSpoolLoads(box)
  const externalWithBox = !isBox && !box.mappingLocked && externalSpoolUnloadsWithBox(box) && box.externalAtToolhead
  const externalLoadWithBox = !isBox && !box.mappingLocked && externalSpoolLoadsWithBox(box)
  let unload = (base && atHubLoaded) || (external && box.toolheadFilament === true) || externalWithBox
  let eject = base
  // Filament stranded between the hub and the toolhead can be unloaded or ejected even while a failed flow is paused,
  // from the slot at the hub when that's known, as Valve Oil refuses any other.
  if (box.strandedRecovery && isBox && slot.present) {
    const ok = box.strandedSlot == null || box.strandedSlot === slot.index
    unload = ok
    eject = ok
  }
  // While printing, a slot the print doesn't use ejects with Valve Oil's VO_BOX_SLOT_EJECT, which doesn't hold the
  // print, and its filament can be edited.
  if (box.spareEject.includes(slot.index)) eject = true
  // Nothing pulls back the rest of a slot that ran out.
  const rest = isBox && box.runOut?.slot === slot.index
  if (rest) unload = eject = false
  const spare = box.spareSlots.includes(slot.index)
  return {
    load: (base && box.enabled && (!atHubLoaded || rest) && !tangled && !leftOut && !box.externalAtHub) || (external && box.toolheadFilament === false) || externalLoadWithBox,
    unload,
    eject,
    rfid: base && !needsUnload && !leftOut,
    rfidHint: !needsUnload ? null : box.runOut ? t('box.slot.purge_to_read', { slot: qidiBoxSlotLabel(box.runOut.slot) }) : loaded != null && loaded < QIDI_BOX_EXTERNAL_SLOT
      ? t('box.slot.unload_to_read_slot', { slot: qidiBoxSlotLabel(loaded) })
      : t('box.slot.unload_to_read'),
    edit: (!box.busy || spare) && slot.present && box.canEditFilament,
    // A spool on an empty slot's rollers can be tagged before its filament is fed.
    writeTag: box.canWriteTag && isBox && !box.busy && !leftOut,
    jog: box.canJog && isBox && box.jogFree,
    cut: box.canCut && !box.mappingLocked,
    purge: rest && !box.busy,
    hint: box.strandedRecovery ? strandedHint(box, slot)
      : base && box.enabled && box.externalAtHub && !box.mappingLocked ? t('box.slot.external_at_hub') : null,
    tangled,
    leftOut,
  }
}

export type ShownButtons = { load: boolean; unload: boolean; eject: boolean; cut: boolean; purge: boolean }

/**
 * Which of Load, Unload, Eject, Cut, and Purge the rest a slot shows: only those that fit where its filament is. Unload and Eject once
 * it's at the toolhead, Load and Eject while it's at its slot (Eject alone with Use QIDI Box off), and Cut only for
 * the filament at the toolhead. An empty
 * slot has none of them. A slot that ran out with its rest in the toolhead shows Purge the rest, and Load once it has
 * new filament. With no Box, the external spool shows Load or Unload as the toolhead sensor says, and both
 * when it says nothing. A Tangled slot, and one on a Box left out until it's flashed, don't show Load. The VO screen's `shown_buttons` is the same.
 */
export function shownButtons(box: BoxState, slot: QidiBoxSlot): ShownButtons {
  const a = fittingActions(box, slot)
  if (slot.index === QIDI_BOX_EXTERNAL_SLOT) {
    const cut = box.canCut && box.loadedSlot === slot.index
    if (externalSpoolLoads(box)) return { load: box.toolheadFilament !== true, unload: box.toolheadFilament !== false, eject: false, cut, purge: false }
    return { load: externalSpoolLoadsWithBox(box), unload: box.toolheadFilament !== false && externalSpoolUnloadsWithBox(box) && !box.runOut, eject: false, cut, purge: false }
  }
  if (box.runOut?.slot === slot.index) return { load: slot.present && box.enabled && !a.tangled && !a.leftOut, unload: false, eject: false, cut: false, purge: true }
  if (!slot.present) return { load: false, unload: false, eject: false, cut: false, purge: false }
  // At the toolhead: the hub sensor has it from this slot, stranded filament from it, or QIDI's loaded slot.
  const atToolhead = a.unload || (!a.load && box.loadedSlot === slot.index)
  // With Use QIDI Box off the Box loads nothing (vo_box_motion refuses it), so Load is hidden. Unload and
  // Eject stay, for a slot loaded before the switch was turned off.
  return { load: !atToolhead && box.enabled && !a.tangled && !a.leftOut && !box.externalAtHub, unload: atToolhead, eject: true, cut: box.canCut && atToolhead, purge: false }
}

/** Whether Klipper's status shows the flow `sent` asked for: its slot's, the failed step running again, or none left. */
export function sentRuns(status: PrinterState['status'], sent: BoxSent): boolean {
  const task = qidiBoxTask(status)
  if (sent.action === 'stop') return task == null
  if (sent.action === 'retry') return !task?.paused
  // A cut runs no flow, so only its answer ends it.
  if (sent.action === 'cut') return false
  return task != null && !task.paused && record(status.vo_box_motion?.task).active_slot === sent.slot
}

/** The card says it's waiting for the printer: a command was sent, and no running flow has progress to show instead. */
export const boxWaiting = (box: BoxState) => box.sent != null && (box.task == null || box.task.paused || box.sent.action === 'stop')

/** Loaded Box slots the print continues between when one runs out, lettered in slot order. */
export type RunoutGroup = { letter: string; members: number[] }
export type RunoutGroups = Record<number, RunoutGroup>

/** vo_box_runout_continue's mode, or Same type and color, its default, while Klipper hasn't reported one. */
export const boxRunoutMode = (mode: unknown): BoxRunoutMode => (BOX_RUNOUT_MODES as readonly unknown[]).includes(mode) ? (mode as BoxRunoutMode) : 'pause'

// A filament type as vo_box_runout_continue's same_type compares it: whitespace collapsed, in any case.
const typeKey = (type: string | null) => (type ?? '').replace(/\s+/g, ' ').trim().toUpperCase()

/**
 * Loaded Box slots a print continues between when one runs out: those of the same filament type, in any color, or of
 * the same type and colors, any brand. None while a runout pauses the print, and none for a slot without a type, or
 * without a color when the color has to match. A saved backup order for a slot (backupSource) comes before these.
 */
export function runoutGroups(slots: QidiBoxSlot[], mode: BoxRunoutMode): RunoutGroups {
  if (mode === 'pause') return {}
  const byKey = new Map<string, number[]>()
  for (const slot of slots) {
    const type = typeKey(slot.type)
    if (slot.index === QIDI_BOX_EXTERNAL_SLOT || !slot.present || !type || (mode === 'type_color' && !slot.colors.length)) continue
    const key = mode === 'type' ? type : `${type}\n${[...new Set(slot.colors)].sort().join()}`
    byKey.set(key, [...(byKey.get(key) ?? []), slot.index])
  }
  const groups: RunoutGroups = {}
  const shared = [...byKey.values()].filter((members) => members.length > 1)
  shared.forEach((members, i) => {
    const group = { letter: String.fromCharCode(65 + i), members }
    for (const member of members) groups[member] = group
  })
  return groups
}

function strandedHint(box: BoxState, slot: QidiBoxSlot) {
  const at = box.strandedSlot
  if (at == null) return t('box.slot.stranded')
  const label = qidiBoxSlotLabel(at)
  return at === slot.index ? t('box.slot.stranded_here', { slot: label }) : t('box.slot.stranded_elsewhere', { slot: label })
}

/** What a slot holds, as the Box card's overline: the slot, its tools, and whether it's loaded. */
export function slotOverline(box: BoxState, slot: QidiBoxSlot) {
  // With no Box, the external spool has a card of its own, and prints use it whatever the tool map says.
  if (box.boxCount === 0) return box.loadedSlot === slot.index ? t('box.slot.at_toolhead') : t('box.slot.not_at_toolhead')
  const tools = box.toolsBySlot[slot.index] ?? []
  const where = slot.index === QIDI_BOX_EXTERNAL_SLOT ? [t('box.external_spool')] : [t('box.box_n', { n: Math.floor(slot.index / 4) + 1 }), slot.label]
  const state = box.loadedSlot === slot.index ? t('box.slot.loaded') : externalIdle(box, slot) ? t('box.slot.not_loaded') : null
  return [...where, ...tools, state].filter(Boolean).join(' · ')
}

/** The slots a Box slot's print continues from when it runs out, or null while a runout pauses the print. */
export function runoutText(box: BoxState, slot: QidiBoxSlot) {
  if (box.runoutMode === 'pause') return null
  const group = box.runoutGroups[slot.index]
  if (!group) return t('box.slot.runout_none')
  return t('box.slot.runout_with', { slots: group.members.filter((m) => m !== slot.index).map(qidiBoxSlotLabel).join(', ') })
}

/** A slot tile's state: marked Tangled, loaded to the toolhead, parked at the hub, ready at its inlet, or empty. */
export function slotStatus(box: BoxState, slot: QidiBoxSlot): 'tangled' | 'loaded' | 'hub' | 'ready' | 'empty' | 'reading' {
  if (slot.reading) return 'reading'
  if (box.tangled.includes(slot.index)) return 'tangled'
  if (box.loadedSlot === slot.index) return 'loaded'
  if (box.hubSensor === 0 && box.hubSlot === slot.index) return 'hub'
  return slot.present ? 'ready' : 'empty'
}

/**
 * The Box card's Use QIDI Box switch (enable_box), which sets every later print's filament source: shown with a Box
 * attached, and fixed, showing what the print uses, while Klipper isn't ready or a print is running or paused.
 */
export function boxSwitch(box: Pick<BoxState, 'boxCount' | 'printState'>, klippyReady: boolean): { shown: boolean; locked: boolean } {
  return { shown: box.boxCount > 0, locked: !klippyReady || box.printState === 'printing' || box.printState === 'paused' }
}

// QIDI's Box settings are saved variables its Box modules read.
// Klipper keeps QIDI's auto_reload_detect on itself, since Valve Oil's runout setting decides what a runout does.
export type BoxSetting = 'auto_read_rfid' | 'auto_init_detect' | 'enable_box'

// Unloads and ejects run cold between prints, the external spool's too, wherever Valve Oil can cut cold.
const cold = (box: BoxState) => (box.canCut && box.printState !== 'paused' ? ' COLD=1' : '')

const heaterCommand = (heater: string, target: number) => gcode`SET_HEATER_TEMPERATURE HEATER=${heater.replace(/^heater_generic /, '')} TARGET=${target}`

/** What a spool tag write puts on the tag: QIDI's block, or an OpenSpool record (box_rfid.py `FORMAT`). */
export type TagFormat = 'qidi' | 'openspool'
/** The format last written, in Valve Oil UI's database namespace, which the VO screen shares; the next write starts on it. */
export const TAG_FORMAT_KEY = 'box.tag_format'

/** A stored tag format: anything but `openspool` reads as QIDI. */
export function tagFormat(value: unknown): TagFormat {
  return value === 'openspool' ? 'openspool' : 'qidi'
}

/** The filament the Box sets a slot to from a written tag: the one written, or for an OpenSpool tag the library's match
 * (`reads_as`, null when none matches). Until the printer reports the result, the one written. */
export function tagSets(format: TagFormat, written: string, result?: { reads_as?: string | null } | null): string | null {
  if (format !== 'openspool' || !result) return written
  return result.reads_as ?? null
}

/**
 * The format of the NFC tag a Box slot's spool was read from, as vo_box_rfid's slot_tags names it. A QIDI tag that also
 * carries a filament name (`qidi+name`) is QIDI's, and a format this list doesn't know is a generic NFC tag (`nfc`).
 */
export type SlotTagFormat = 'qidi' | 'openspool' | 'bambu' | 'creality' | 'anycubic' | 'elegoo' | 'tigertag' | 'opentag3d' | 'snapmaker' | 'nfc'

// Each format's name, the same in every language.
const SLOT_TAG_NAMES: Record<Exclude<SlotTagFormat, 'nfc'>, string> = {
  qidi: 'QIDI',
  openspool: 'OpenSpool',
  bambu: 'Bambu Lab',
  creality: 'Creality',
  anycubic: 'Anycubic',
  elegoo: 'Elegoo',
  tigertag: 'TigerTag',
  opentag3d: 'OpenTag3D',
  snapmaker: 'Snapmaker',
}

/** A slot_tags value as a format, or null when it names none. */
export function slotTagFormat(layout: unknown): SlotTagFormat | null {
  if (typeof layout !== 'string' || !layout) return null
  if (layout === 'qidi+name') return 'qidi'
  return Object.hasOwn(SLOT_TAG_NAMES, layout) ? (layout as SlotTagFormat) : 'nfc'
}

/** The format of each slot's tag in vo_box_rfid's slot_tags (`"slot<N>"`, N from 0 to 15), keyed by slot. */
export function slotTags(rfid: unknown): Record<number, SlotTagFormat> {
  const out: Record<number, SlotTagFormat> = {}
  for (const [key, layout] of Object.entries(record(record(rfid).slot_tags))) {
    const slot = /^slot(\d{1,2})$/.exec(key)
    const format = slotTagFormat(layout)
    if (slot && Number(slot[1]) < 16 && format) out[Number(slot[1])] = format
  }
  return out
}

/** A tag format's name, or null for a generic NFC tag. */
export const slotTagName = (format: SlotTagFormat): string | null => (format === 'nfc' ? null : SLOT_TAG_NAMES[format])

/** What a slot's tag mark says: that its filament was set from the spool's tag, and the tag's format when it has one. */
export function slotTagLabel(format: SlotTagFormat): string {
  const name = slotTagName(format)
  return name ? t('box.slot_tag.read', { format: name }) : t('box.slot.from_tag')
}

/**
 * A QIDI Box spool whose blank tag Valve Oil asks about (vo_box_rfid's blank_tags): QIDI's read of the slot found no
 * tag it accepts while a blank tag came past the reader. `tag` names the tag. A question is open until the operator
 * answers it with a filament or asks never to be asked about that tag again.
 */
export type BlankTagQuestion = { slot: number; label: string; tag: string }

/** The Box's blank tag questions not yet answered, in slot order. An answered one names its filament. */
export function blankTagQuestions(rfid: unknown): BlankTagQuestion[] {
  const entries = record(rfid).blank_tags
  const out: BlankTagQuestion[] = []
  for (const entry of Array.isArray(entries) ? entries : []) {
    const { slot, label, tag, filament } = record(entry)
    if (typeof filament === 'string' && filament) continue
    if (typeof slot !== 'number' || !Number.isInteger(slot) || slot < 0 || slot > 15 || typeof tag !== 'string' || !tag) continue
    out.push({ slot, label: typeof label === 'string' && label ? label : qidiBoxSlotLabel(slot), tag })
  }
  return out.sort((a, b) => a.slot - b.slot)
}

/** A blank tag question's key among those put off for now: its slot and tag, so another spool in the slot asks again. */
export const blankTagKey = (q: Pick<BlankTagQuestion, 'slot' | 'tag'>) => `${q.slot}:${q.tag}`

/**
 * The blank tag question to ask now: the first open one not put off in this browser session (`notNow`, by
 * blankTagKey), once Klipper is ready and has VO_BOX_RFID_BLANK_TAG to answer it with, on a slot whose filament can be
 * set now, as the VO screen asks: with the Box free, or a spare slot while printing. Null when there's none.
 */
export function blankTagQuestion(
  s: Pick<PrinterState, 'conn' | 'klippy' | 'commands' | 'status'>,
  notNow: readonly string[],
  box: Pick<BoxState, 'busy' | 'spareSlots' | 'hasController'>,
): BlankTagQuestion | null {
  if (s.conn !== 'open' || s.klippy !== 'ready' || !hasCommand(s.commands, 'VO_BOX_RFID_BLANK_TAG') || !box.hasController) return null
  return blankTagQuestions(s.status.vo_box_rfid).find((q) => !notNow.includes(blankTagKey(q)) && (!box.busy || box.spareSlots.includes(q.slot))) ?? null
}

// A tag's colors as box_rfid.py's COLORS takes them: RRGGBB, upper case, comma separated.
const tagColors = (colors: string[]) => colors.map((c) => c.replace('#', '').toUpperCase()).join(',')

export const boxCommands = {
  load: (box: BoxState, slot: number) => (box.hasController ? gcode`LOAD_FILAMENT_CONTROL SLOT=${slot}` : gcode`E_LOAD slot=${slot}`),
  unload: (box: BoxState, slot: number) => (box.hasController ? gcode`UNLOAD_FILAMENT_CONTROL SLOT=${slot}${cold(box)}` : gcode`E_UNLOAD slot=${slot}`),
  eject: (box: BoxState, slot: number) => (box.spareSlots.includes(slot) ? gcode`VO_BOX_SLOT_EJECT SLOT=${slot}` : box.hasController ? gcode`EJECT_FILAMENT_CONTROL SLOT=${slot}${cold(box)}` : gcode`E_BOX slot=${slot}`),
  rfid: (box: BoxState, slot: number) => (box.hasController ? gcode`READ_RFID SLOT=${slot}` : gcode`RFID_READ SLOT=slot${slot}`),
  writeTag: (slot: number, filamentId: string, colors: string[], format: TagFormat = 'qidi') =>
    gcode`VO_BOX_RFID_WRITE SLOT=${slot} FILAMENT=${filamentId} COLORS=${tagColors(colors)}` + (format === 'openspool' ? ' FORMAT=OPENSPOOL' : ''),
  /** Answers a slot's blank tag question: sets the slot now, and writes the tag the next time it comes past the reader. */
  blankTag: (slot: number, filamentId: string, colors: string[]) => gcode`VO_BOX_RFID_BLANK_TAG SLOT=${slot} FILAMENT=${filamentId} COLORS=${tagColors(colors)}`,
  /** Never asks about the slot's blank tag again. */
  ignoreBlankTag: (slot: number) => gcode`VO_BOX_RFID_BLANK_TAG SLOT=${slot} IGNORE=1`,
  /** Purges the rest of the slot that ran out at the chute, or stops asking about it. */
  purgeRest: () => 'VO_BOX_PURGE_REST',
  leaveRest: () => 'VO_BOX_PURGE_REST LEAVE=1',
  cut: () => 'VO_CUT_FILAMENT',
  bladeReplaced: () => 'VO_BLADE_REPLACED',
  jog: (slot: number, mm: number) => gcode`VO_BOX_SLOT_JOG SLOT=${slot} DISTANCE=${mm}`,
  retry: () => 'FLOW_RETRY',
  clearTangled: (slot: number) => gcode`VO_BOX_TANGLE_CLEAR SLOT=${slot}`,
  feedAgain: () => 'VO_BOX_FEED_RETRY',
  stop: () => 'FLOW_STOP',
  mapTool: (tool: number, slot: number) => gcode`SAVE_VARIABLE VARIABLE=value_t${tool} VALUE="'slot${slot}'"`,
  // QIDI's SET_ENABLE_INIT_READ_RFID only saves its variable, so that stays a direct save.
  setting: (name: BoxSetting, on: boolean, box?: Pick<BoxState, 'rfidViaController'>) => (name === 'auto_read_rfid' && box?.rfidViaController ? gcode`SET_ENABLE_RFID_READ ENABLE=${on ? 1 : 0}` : gcode`SAVE_VARIABLE VARIABLE=${name} VALUE=${on ? 1 : 0}`),
  tool: (tool: number) => gcode`T${tool}`,
  heater: heaterCommand,
  // Valve Oil's timed heat takes over QIDI's drying commands. TIME is whole hours, and starting again on a Box that
  // already heats replaces its target and its end.
  heatFor: (boxNumber: number, temp: number, hours: number) => gcode`BOX_START_DRYING BOX=${boxNumber} TEMP=${temp} TIME=${hours}`,
  // Ending the timer turns the heater off, so the target goes straight back on in the same script, with nothing between.
  clearTime: (boxNumber: number, heater: string, target: number) => `${gcode`BOX_STOP_DRYING BOX=${boxNumber}`}\n${heaterCommand(heater, target)}`,
}

// ---- the filament cutter's cuts (vo_cold_cut) ----

/** Cuts counted in all and by the blade in use, with when counting started and when the blade was last replaced. */
export type CutCount = { total: number; blade: number; since: number | null; replaced: number | null }

/** The counts in vo_cold_cut's status, or null when it has none. */
export function cutCount(value: unknown): CutCount | null {
  const { total, blade, since, replaced } = record(record(value).cuts)
  if (typeof total !== 'number' || typeof blade !== 'number') return null
  return { total, blade, since: num(since), replaced: num(replaced) }
}

// ---- Box load and unload motion (vo_box_motion), the same settings on every printer, for all slots or one slot ----

export type BoxMotionLimit = { min: number; max: number; unit: string }
/** A slot's own saved settings, null or missing where it uses the setting for all slots, and what its flows use. */
export type BoxMotionSlot = {
  settings: Record<string, unknown>
  effective: Record<string, number>
  /** The lengths the printer tuned the slot to from its loads and unloads. */
  measured: Record<string, number>
}
/** `settings` are saved for all slots, null or missing where unset, and `defaults` are this printer's. */
export type BoxMotion = {
  fields: string[]
  limits: Record<string, BoxMotionLimit>
  defaults: Record<string, number>
  settings: Record<string, unknown>
  effective: Record<string, number>
  /** Keyed by QIDI's slot number. */
  slots: Record<number, BoxMotionSlot>
  problems: string[]
}
/** All slots, or one slot by QIDI's number. */
export type BoxMotionScope = 'all' | number

const numbers = (v: unknown): Record<string, number> => Object.fromEntries(Object.entries(record(v)).filter((e): e is [string, number] => typeof e[1] === 'number'))

export function boxMotion(value: unknown): BoxMotion | null {
  const m = record(value)
  if (!Array.isArray(m.fields)) return null
  const limits: Record<string, BoxMotionLimit> = {}
  for (const [f, l] of Object.entries(record(m.limits))) {
    const { min, max, unit } = record(l)
    if (typeof min === 'number' && typeof max === 'number') limits[f] = { min, max, unit: typeof unit === 'string' ? unit : '' }
  }
  const slots: Record<number, BoxMotionSlot> = {}
  for (const [key, s] of Object.entries(record(m.slots))) {
    const n = qidiBoxSlotNumber(key)
    if (n != null && n !== QIDI_BOX_EXTERNAL_SLOT) slots[n] = { settings: record(record(s).settings), effective: numbers(record(s).effective), measured: numbers(Object.fromEntries(Object.entries(record(record(s).measured)).map(([f, m]) => [f, record(m).value]))) }
  }
  return {
    fields: m.fields.filter((f): f is string => typeof f === 'string' && f in limits),
    limits,
    defaults: numbers(m.defaults),
    settings: record(m.settings),
    effective: numbers(m.effective),
    slots,
    problems: Array.isArray(m.problems) ? m.problems.filter((p): p is string => typeof p === 'string') : [],
  }
}

const isSet = (v: unknown) => v != null

/** A typed value Klipper refuses: not a whole number, or outside the setting's limits. Blank is fine. */
export function motionDraftInvalid(m: BoxMotion, field: string, draft: string): boolean {
  const v = draft.trim()
  const l = m.limits[field]
  if (v === '' || !l) return false
  const n = Number(v)
  return !/^\d+$/.test(v) || n < l.min || n > l.max
}

/** A saved value the flows can't use, so they use the default; Apply clears it. */
export const motionSavedInvalid = (m: BoxMotion, field: string, v: unknown) => isSet(v) && (typeof v !== 'number' || motionDraftInvalid(m, field, String(v)))

export const motionSaved = (m: BoxMotion, scope: BoxMotionScope): Record<string, unknown> => (scope === 'all' ? m.settings : (m.slots[scope]?.settings ?? {}))

/** The length the printer measured for a slot, unless a value saved for all slots is used instead. */
export const motionMeasured = (m: BoxMotion, scope: BoxMotionScope, field: string): number | undefined =>
  scope === 'all' || (isSet(m.settings[field]) && !motionSavedInvalid(m, field, m.settings[field])) ? undefined : m.slots[scope]?.measured[field]

/** What a blank field uses: this printer's default for all slots, and what it measured or the value for all slots for one slot. */
export const motionBlank = (m: BoxMotion, scope: BoxMotionScope, field: string): number | undefined => (scope === 'all' ? m.defaults[field] : (motionMeasured(m, scope, field) ?? m.effective[field]))

/** The settings a slot has its own value for. */
export const motionOwn = (m: BoxMotion, slot: number) => m.fields.filter((f) => isSet(m.slots[slot]?.settings[f]))

// What unsets a value: for all slots back to the default, for one slot back to the setting for all slots.
const clearWord = (scope: BoxMotionScope) => (scope === 'all' ? 'default' : 'global')
const motionCommand = (scope: BoxMotionScope, params: string[]) => (scope === 'all' ? 'VO_BOX_MOTION ' : gcode`VO_BOX_MOTION SLOT=${scope} `) + params.join(' ')

/**
 * VO_BOX_MOTION with the scope's changed fields, '' when nothing changed, or null while a typed value is invalid. A
 * cleared field, or an untouched saved value the flows can't use, is unset.
 */
export function boxMotionCommand(m: BoxMotion, scope: BoxMotionScope, drafts: Record<string, string>): string | null {
  const saved = motionSaved(m, scope)
  const params: string[] = []
  for (const f of m.fields) {
    const K = f.toUpperCase()
    if (!(f in drafts)) {
      if (motionSavedInvalid(m, f, saved[f])) params.push(`${K}=${clearWord(scope)}`)
      continue
    }
    const v = drafts[f].trim()
    if (motionDraftInvalid(m, f, v)) return null
    if (v === '') {
      if (isSet(saved[f])) params.push(`${K}=${clearWord(scope)}`)
    } else if (Number(v) !== saved[f]) params.push(gcode`${K}=${Number(v)}`)
  }
  return params.length ? motionCommand(scope, params) : ''
}

/** Unsets one setting of the scope, leaving the others as saved. */
export const boxMotionFieldResetCommand = (scope: BoxMotionScope, field: string) => motionCommand(scope, [`${field.toUpperCase()}=${clearWord(scope)}`])

/**
 * Unsets every saved value of the scope, and what the printer measured, so it measures again; for all slots, every
 * slot's too. Null when there is nothing to reset.
 */
export function boxMotionResetCommand(m: BoxMotion, scope: BoxMotionScope): string | null {
  const slots = scope === 'all' ? Object.keys(m.slots).map(Number) : [scope]
  const saved = m.fields.some((f) => isSet(motionSaved(m, scope)[f])) || slots.some((slot) => motionOwn(m, slot).length > 0 || Object.keys(m.slots[slot]?.measured ?? {}).length > 0)
  return saved ? motionCommand(scope, ['RESET=1']) : null
}

/** Names as one list in the language shown: "1A, 1B, and 1C". */
export function listAnd(items: string[]): string {
  return new Intl.ListFormat(locale(), { type: 'conjunction' }).format(items)
}

/**
 * Seconds left in a Box's timed heat, or null while it holds until turned off. It counts down from the end the printer
 * reports, by the printer's clock, up to the whole minute like a kitchen timer, so a heat for 8 hours shows 8 hours
 * the moment it starts.
 */
export function heatLeft(c: BoxClimate | undefined, now: number): number | null {
  if (!c?.target || c.endsAt == null) return null
  return Math.max(0, Math.ceil((c.endsAt - now) / 60) * 60)
}

/** Highest Box heater target: the lowest Box limit among loaded filaments, capped by the heater's config. */
export function boxHeaterMax(box: BoxState, boxNumber: number, configMax: number | undefined): number {
  const cfg = configMax ?? 65
  return Math.min(boxHeatLimiters(box, boxNumber)[0]?.boxMaxTemp ?? cfg, cfg)
}

/** The present slots of a Box whose filament sets its heater limit, the lowest Box limit among them. */
export function boxHeatLimiters(box: BoxState, boxNumber: number): QidiBoxSlot[] {
  const inBox = box.slots.filter((sl) => sl.index !== QIDI_BOX_EXTERNAL_SLOT && Math.floor(sl.index / 4) === boxNumber - 1 && sl.present && sl.boxMaxTemp != null)
  const low = Math.min(...inBox.map((sl) => sl.boxMaxTemp!))
  return inBox.filter((sl) => sl.boxMaxTemp === low)
}

export function slotByIndex(box: BoxState, index: number | null | undefined) {
  return index == null ? undefined : box.slots.find((s) => s.index === index)
}
