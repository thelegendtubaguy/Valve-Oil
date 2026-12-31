import { num } from '../../lib/json'

// Whether Klipper uses a filament's pressure curve in place of the print file's pressure advance
// (klipper/klippy/kinematics/extruder.py), and whose it is.
export function curveInUse(extruder: Record<string, unknown> | undefined): { name: string } | null {
  if (extruder?.pressure_curve !== true) return null
  return { name: typeof extruder.pressure_curve_name === 'string' ? extruder.pressure_curve_name : '' }
}

export type FlowHold = 'held' | 'slowing' | 'off'

/** The loaded filament's max flow in mm³/s where prints are held to it, and whether it slows this print or is off for it. */
export function flowLimit(status: Record<string, unknown> | undefined): { limit: number; hold: FlowHold } | null {
  const limit = num(status?.limit)
  if (limit == null || limit <= 0) return null
  return { limit, hold: status?.unlimited === true ? 'off' : status?.slowing === true ? 'slowing' : 'held' }
}

/** Holds the print that runs to the loaded filament's max flow, or lets it go faster until it ends. */
export const holdToFlow = (on: boolean) => `VO_MAX_FLOW_LIMIT ENABLE=${on ? 1 : 0}`
