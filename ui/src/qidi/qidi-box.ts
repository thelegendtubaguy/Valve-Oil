// Ported from the Valve Oil Fluidd fork (GPL-3.0), src/util/qidi-box.ts at
// github.com/thelegendtubaguy/fluidd qidi@6405679. Valve Oil UI is now its source.
// QIDI Box slots: Box 1 holds slots 0-3 (1A-1D), Box 2 slots 4-7 (2A-2D), and so on; slot 16 is the external spool.

import { t } from '../i18n'
import { at, isRecord, record } from '../lib/json'
import type { Status } from '../state/printer'

export const QIDI_BOX_EXTERNAL_SLOT = 16

/** What a filament looks like: its colors as #RRGGBB, the main one first, and whether they blend along it or run side by side. */
export interface FilamentLook {
  colors: string[];
  gradient: boolean;
}

export interface QidiBoxSlot extends FilamentLook {
  index: number;
  label: string;
  present: boolean;
  filamentId: string | null;
  name: string | null;
  type: string | null;
  vendor: string | null;
  minTemp: number | null;
  maxTemp: number | null;
  boxMaxTemp: number | null;
  reading: boolean;
}

// An entry of the firmware filament database (01.01.07.01 filament-0.4.json), keyed by its QF filament ID.
export interface QidiFilament {
  id: string;
  name: string;
  type: string;
  vendor: string;
}

export interface QidiBoxTool {
  tool: number;
  type: string;
  color: string;
}

export interface QidiBoxFileTools {
  tools: QidiBoxTool[];
  named: boolean;
}

// File metadata naming the tools a print uses, from QIDI's Moonraker (used_extruders, preset_colours) or upstream.
export interface QidiBoxFileMetadata {
  used_extruders?: number[];
  referenced_tools?: number[];
  preset_colours?: string[];
  filament_colors?: string[];
  extruder_colors?: string[];
  filament_type?: string[];
}

// The tools a file prints with. A file whose metadata names none can select any filament of its slicer project,
// so all of them are listed, or T0 when the project lists none.
export const qidiBoxFileTools = (file: QidiBoxFileMetadata): QidiBoxFileTools => {
  const colors = file.preset_colours ?? file.filament_colors ?? file.extruder_colors ?? []
  const types = file.filament_type ?? []
  const listed = [...new Set(file.used_extruders ?? file.referenced_tools ?? [])]
  const named = listed.length > 0
  const tools = named ? listed : [...Array(Math.max(colors.length, types.length, 1)).keys()]

  return {
    tools: tools.map(tool => ({
      tool,
      type: types[tool] ?? '',
      color: colors[tool] ?? ''
    })),
    named
  }
}

export const qidiBoxSlotLabel = (index: number): string => index === QIDI_BOX_EXTERNAL_SLOT
  ? t('box.external_short')
  : `${Math.floor(index / 4) + 1}${String.fromCharCode(65 + (index % 4))}`

// Saved slot references such as value_tN and slot_sync read 'slotN'.
export const qidiBoxSlotNumber = (value: unknown): number | null => {
  const match = /^slot(\d+)$/.exec(String(value ?? ''))

  return match ? parseInt(match[1], 10) : null
}

export const parseQidiFilamentDatabase = (data: unknown): QidiFilament[] => {
  if (data == null || typeof data !== 'object') return []

  return Object.entries(data as Record<string, Record<string, unknown>>)
    .filter(([, entry]) => typeof entry?.filament_id === 'string' && /^[A-Z]+\d+$/.test(entry.filament_id))
    .map(([name, entry]) => ({
      id: String(entry.filament_id),
      name,
      type: String(entry.type ?? ''),
      vendor: String(entry.filament_vendor ?? '')
    }))
}

export const normalizeQidiColor = (value: unknown): string | null => {
  const color = Array.isArray(value) ? value[0] : value
  const match = typeof color === 'string' ? /^#?([0-9a-f]{6})$/i.exec(color.trim()) : null

  return match ? `#${match[1].toUpperCase()}` : null
}

/** Every color of a list, or of text with commas between them, without what isn't one. */
export const qidiColors = (value: unknown): string[] =>
  (Array.isArray(value) ? value : String(value ?? '').split(',')).map(normalizeQidiColor).filter(c => c != null)

/** Whether two filaments have the same colors, in any order, as vo_box_runout_continue's same_colors compares them. */
export const sameColors = (a: readonly string[], b: readonly string[]): boolean =>
  a.every(c => b.includes(c)) && b.every(c => a.includes(c))

// Black or white, whichever reads better on the color.
export const qidiTextColor = (color: string | null): string => {
  const hex = normalizeQidiColor(color)

  if (hex == null) return 'inherit'

  const [r, g, b] = [1, 3, 5].map(offset => parseInt(hex.substring(offset, offset + 2), 16))

  return (r * 299 + g * 587 + b * 114) / 1000 > 125 ? '#000000' : '#FFFFFF'
}

// A filament close to the card background, black on the dark theme or white on the light one, needs an outline to
// stay visible.
export const qidiColorNearBackground = (color: string | null, dark: boolean): boolean => {
  const hex = normalizeQidiColor(color)

  if (hex == null) return false

  const [r, g, b] = [1, 3, 5].map(offset => parseInt(hex.substring(offset, offset + 2), 16))
  const luma = (r * 299 + g * 587 + b * 114) / 255000

  return dark ? luma < 0.25 : luma > 0.85
}

const toNumber = (value: unknown): number | null => {
  const number = typeof value === 'number' ? value : parseFloat(String(value))

  return Number.isFinite(number) ? number : null
}

const toText = (value: unknown): string | null => typeof value === 'string' && value.trim() !== '' ? value.trim() : null

// The fields of a slot's resolved filament.
const FILAMENT_INFO_FIELDS = [
  'index', 'filament_id', 'info_from_rfid', 'read_rfid_state', 'vendor_str', 'filament_str', 'filament_type',
  'color_rgb_str', 'filament_per', 'min_temp', 'max_temp', 'box_min_temp', 'box_max_temp'
]

// Each status of multi_color_controller.box with the slots' filaments read from it, so they're read once per update.
const flatFilaments = new WeakMap<object, Map<number, Record<string, unknown> | undefined>>()

const flatFilament = (flat: Record<string, unknown>, number: number, slot: number) => {
  const key = (position: number, field: string) => `box${number}_filament_info_${position}_${field}`
  const position = [0, 1, 2, 3].find(p => flat[key(p, 'index')] === slot) ?? (key(slot, 'index') in flat ? slot : undefined)

  if (position === undefined) return undefined

  const info: Record<string, unknown> = {}

  for (const field of FILAMENT_INFO_FIELDS) {
    if (key(position, field) in flat) info[field] = flat[key(position, field)]
  }

  return info
}

// Firmware 01.01.07.01 publishes every slot's resolved filament as box_extras.boxes[].filament_info[], a list
// resent whole whenever a Box's humidity or temperature moves. multi_color_controller.box carries the same values
// flattened (boxes[1].filament_info[2].filament_id as box1_filament_info_2_filament_id) and sends only the keys
// that change, so Valve Oil UI subscribes box_extras without boxes when the controller is there.
export const qidiBoxSlotFilament = (printer: Status, index: number): Record<string, unknown> | undefined => {
  if (index === QIDI_BOX_EXTERNAL_SLOT) {
    const info = record(printer.multi_color_controller?.extra).filament_info

    return isRecord(info) ? info : undefined
  }

  const number = Math.floor(index / 4)
  const flat = printer.multi_color_controller?.box

  if (isRecord(flat)) {
    let slots = flatFilaments.get(flat)

    if (!slots) flatFilaments.set(flat, (slots = new Map()))
    if (!slots.has(index)) slots.set(index, flatFilament(flat, number, index % 4))

    const info = slots.get(index)

    if (info) return info
  }

  const infos = record(at(printer.box_extras?.boxes, number)).filament_info

  if (Array.isArray(infos)) {
    const info: unknown = infos.find(info => record(info).index === index % 4) ?? infos[index % 4]

    return isRecord(info) ? info : undefined
  }
}

// Earlier firmware saves a slot's filament ID and color. A number for the color is an ID in QIDI's own list, which
// isn't read here, so it gives no color.
const legacyFilament = (variables: Record<string, unknown>, index: number): Record<string, unknown> => {
  const colorId = variables[`color_slot${index}`]

  return {
    filament_id: variables[`filament_slot${index}`],
    color_rgb_str: typeof colorId === 'number' || /^\d+$/.test(String(colorId)) ? null : colorId
  }
}

export const qidiBoxSlots = (printer: Status): QidiBoxSlot[] => {
  const variables = record(printer.save_variables?.variables)
  const boxCount = Math.max(0, Math.min(4, toNumber(variables.box_count) ?? 0))
  const indexes = [...Array.from({ length: boxCount * 4 }, (_, index) => index), QIDI_BOX_EXTERNAL_SLOT]

  return indexes.map(index => {
    const info = qidiBoxSlotFilament(printer, index) ?? legacyFilament(variables, index)
    const stepper = printer[`box_stepper slot${index}`]
    const colors = qidiColors(info?.color_rgb_str)
    // Valve Oil's own, which counts only while the slot has these colors (spool_library.py).
    const blended = qidiColors(variables[`vo_gradient_slot${index}`])

    return {
      index,
      label: qidiBoxSlotLabel(index),
      // A Box slot's runout_button reads 0 while filament is at its inlet.
      present: index === QIDI_BOX_EXTERNAL_SLOT || stepper?.runout_button === 0,
      filamentId: info?.filament_id != null ? String(info.filament_id) : null,
      name: toText(info?.filament_str),
      type: toText(info?.filament_type),
      vendor: toText(info?.vendor_str),
      colors,
      gradient: colors.length > 1 && colors.join() === blended.join(),
      minTemp: toNumber(info?.min_temp),
      maxTemp: toNumber(info?.max_temp),
      boxMaxTemp: toNumber(info?.box_max_temp),
      reading: stepper?.rfid_state === 1
    }
  })
}

const sameType = (a: string | null, b: string) => a != null && a.toUpperCase() === b.trim().toUpperCase()

const colorDistance = (a: string | null, b: string | null): number => {
  const ca = normalizeQidiColor(a)
  const cb = normalizeQidiColor(b)

  if (ca == null || cb == null) return Number.MAX_SAFE_INTEGER

  return [1, 3, 5].reduce((sum, offset) => {
    const delta = parseInt(ca.substring(offset, offset + 2), 16) - parseInt(cb.substring(offset, offset + 2), 16)

    return sum + delta * delta
  }, 0)
}

// Loaded Box slots a tool can print from: those holding the same filament type.
export const qidiBoxSlotsForTool = (tool: QidiBoxTool, slots: QidiBoxSlot[]): QidiBoxSlot[] => slots
  .filter(slot => slot.index !== QIDI_BOX_EXTERNAL_SLOT && slot.present && sameType(slot.type, tool.type))

/** How far a slot's nearest color is from a tool's. */
const slotDistance = (color: string, slot: QidiBoxSlot) => Math.min(Number.MAX_SAFE_INTEGER, ...slot.colors.map(c => colorDistance(color, c)))

// Matches each tool, in order, to the nearest-colored unused slot of its type, as QIDI's Fluidd did. A black tool takes
// a black spool before a black and red one.
// A tool left without an unused slot stays unassigned; it can still share a slot when chosen by hand.
export const matchQidiBoxSlots = (tools: QidiBoxTool[], slots: QidiBoxSlot[]): Record<number, number | null> => {
  const used = new Set<number>()
  const result: Record<number, number | null> = {}

  for (const tool of tools) {
    const slot = qidiBoxSlotsForTool(tool, slots)
      .filter(slot => !used.has(slot.index))
      .sort((a, b) => slotDistance(tool.color, a) - slotDistance(tool.color, b) || a.colors.length - b.colors.length)[0]

    result[tool.tool] = slot?.index ?? null

    if (slot) used.add(slot.index)
  }

  return result
}

export interface QidiBoxToolButton {
  tool: number;
  slot: QidiBoxSlot;
  active: boolean;
}

// The tools T_MANAGER can load: those mapped to a connected Box slot. It pauses the printer with QDE_004_027 for a
// tool mapped to the external spool or past the connected Boxes, and an unmapped tool defaults to the external spool.
// Of the tools mapped to the slot feeding the extruder, extrude_state's (the last tool T_MANAGER selected) is active,
// or all of them when it names none.
export const qidiBoxToolButtons = (
  toolMap: Record<number, number>,
  slots: QidiBoxSlot[],
  loadedSlot: number | null,
  currentTool: number | null
): QidiBoxToolButton[] => {
  const buttons = Object.entries(toolMap)
    .map(([tool, index]) => ({
      tool: Number(tool),
      slot: slots.find(slot => slot.index === index && slot.index !== QIDI_BOX_EXTERNAL_SLOT)
    }))
    .filter((button): button is { tool: number; slot: QidiBoxSlot } => button.slot != null)
    .sort((a, b) => a.tool - b.tool)
  const feeding = buttons.filter(button => button.slot.index === loadedSlot).map(button => button.tool)
  const active = feeding.includes(currentTool ?? -1) ? [currentTool] : feeding

  return buttons.map(button => ({ ...button, active: active.includes(button.tool) }))
}
