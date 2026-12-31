import { useEffect } from 'react'
import { t } from '../i18n'
import { FLUIDD, keepReading, postItem, readItem, useDbItem } from './database'
import { printer, runGcode } from './printer'
import { presetGcode, type TemperaturePreset } from './preset-gcode'

// The preset shape and the G-code a preset sends are in preset-gcode.ts, which has no import-time side effects.
export { AUX_FAN } from './preset-gcode'
export type { PresetValue, TemperaturePreset } from './preset-gcode'

export const PRESETS_KEY = 'uiSettings.dashboard.tempPresets'

let shown = 0
let stop: () => void
/** Reads the list again each minute while something shows it, as a paired printer can change it at any time. */
function follow() {
  if (++shown === 1) stop = keepReading(FLUIDD, PRESETS_KEY)
  return () => {
    if (--shown === 0) stop()
  }
}

export function usePresets() {
  useEffect(follow, [])
  return useDbItem<TemperaturePreset[]>(FLUIDD, PRESETS_KEY, [])
}

/**
 * Changes the list Moonraker holds now. Moonraker doesn't say when a paired printer's change arrives, and saving the
 * list this page read before would undo it on every printer.
 */
export async function changePresets(change: (presets: TemperaturePreset[]) => TemperaturePreset[]): Promise<void> {
  const held = await readItem(FLUIDD, PRESETS_KEY)
  await postItem(FLUIDD, PRESETS_KEY, change(Array.isArray(held) ? (held as TemperaturePreset[]) : []))
}

/** The preset was removed since this page read it. */
export class PresetRemoved extends Error {
  constructor() {
    super(t('settings.presets.removed'))
  }
}

const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i
const content = ({ name, values, gcode }: TemperaturePreset) =>
  JSON.stringify([name, Object.entries(values).sort(([a], [b]) => (a < b ? -1 : 1)).map(([key, v]) => [key, v.type, v.value, v.active]), gcode ?? ''])

/**
 * Where a preset this page shows is in the list as it is now. One made in Fluidd gets a UUID in place of its number when
 * printers are paired, and is then found by what it sets. Throws PresetRemoved when it's gone.
 */
export function presetIndex(held: TemperaturePreset[], preset: TemperaturePreset): number {
  let i = held.findIndex((p) => p.id === preset.id)
  if (i < 0 && !UUID.test(String(preset.id))) i = held.findIndex((p) => UUID.test(String(p.id)) && content(p) === content(preset))
  if (i < 0) throw new PresetRemoved()
  return i
}

/** The preset as it is now with only what was changed between `opened` and `edited`: its name, its G-code, and each target. */
export function mergePreset(now: TemperaturePreset, opened: TemperaturePreset, edited: TemperaturePreset): TemperaturePreset {
  const values = { ...now.values }
  for (const [key, v] of Object.entries(edited.values)) {
    const was = opened.values[key] ?? { value: 0, active: false }
    if (v.value !== was.value || v.active !== was.active) values[key] = v
  }
  return {
    ...now,
    name: edited.name === opened.name ? now.name : edited.name,
    values,
    gcode: (edited.gcode ?? '') === (opened.gcode ?? '') ? now.gcode : edited.gcode,
  }
}

export function applyPreset(p: TemperaturePreset) {
  return runGcode(presetGcode(p, printer.get().settings))
}
