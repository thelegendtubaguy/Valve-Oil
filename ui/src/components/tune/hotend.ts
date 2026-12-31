// The hotends measured values belong to (Valve Oil's vo_pressure_curve): the ones QIDI sells and the operator's own,
// each a type and a nozzle size, and which of them the operator says is fitted.
import { num, optionalText, records } from '../../lib/json'
import { t, type MessageKey } from '../../i18n'

export type Hotend = { id: string; name: string; size: number; own: boolean }

/** QIDI's types, whose names are translated. The operator's have the name they gave. */
const TYPES: Record<string, MessageKey> = { bimetal: 'tune.hotend.bimetal', tungsten: 'tune.hotend.tungsten' }
/** What a hotend added here may have. The printer refuses the rest. */
export const NAME_LENGTH = 32
export const NOZZLE = { min: 0.1, max: 2 }

export const readHotends = (raw: unknown): Hotend[] =>
  records(raw).flatMap((h) => {
    const [id, name, size, type] = [optionalText(h.id), optionalText(h.name), num(h.size), optionalText(h.type)]
    return id && name && size != null ? [{ id, name: type && TYPES[type] ? t(TYPES[type]) : name, size, own: h.own === true }] : []
  })

/** "Bimetal 0.4 mm" */
export const hotendName = (h: Hotend) => `${h.name} ${h.size} mm`

/** The sizes of each type together, smallest first, with QIDI's types before the operator's. */
export function hotendTypes(all: Hotend[]): { name: string; hotends: Hotend[] }[] {
  const types = new Map<string, Hotend[]>()
  for (const h of all) types.set(h.name, [...(types.get(h.name) ?? []), h])
  return [...types].map(([name, hotends]) => ({ name, hotends: hotends.sort((a, b) => a.size - b.size) }))
}

// Always quoted, so any name goes through as one parameter.
const quoted = (name: string) => `"${name.replace(/\\/g, '\\\\').replace(/"/g, '\\"')}"`
export const chooseHotend = (h: Hotend) => `VO_HOTEND SET=${h.id}`
/** Adds a hotend and chooses it, or chooses the listed one it names. Klipper has QIDI's by their English names only. */
export function addHotend(all: Hotend[], name: string, size: number) {
  const typed = name.trim().toLowerCase()
  const listed = all.find((h) => h.name.toLowerCase() === typed && Math.abs(h.size - size) < 0.001)
  return listed ? chooseHotend(listed) : `VO_HOTEND NAME=${quoted(name.trim())} SIZE=${Number(size.toFixed(2))}`
}
/** Removes hotends with everything measured with them. */
export const removeHotends = (hotends: Hotend[]) => hotends.map((h) => `VO_HOTEND REMOVE=${h.id}`).join('\n')

/** `nozzle`, the nozzle size in a file's metadata, where that isn't the fitted hotend's. */
export function otherNozzle(nozzle: unknown, fitted: Hotend | null): number | null {
  // QIDI's Moonraker gives some numbers as strings.
  const size = Number.parseFloat(String(nozzle ?? ''))
  return fitted && size > 0 && Math.abs(size - fitted.size) > 0.001 ? size : null
}
