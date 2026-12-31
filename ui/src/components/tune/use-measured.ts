// What this printer has measured of a filament, for wherever a filament or spool is shown. A measurement holds for the
// printer it was made on, so it's never shared with paired printers.
import { useMemo } from 'react'
import { usePrinter } from '../../state/printer'
import { measureStatus, type MeasuredFilament } from './filament-measure'

export type MeasuredHere = {
  /** The printer can measure, or already has. Without it nothing is said about measuring. */
  known: boolean
  measured: MeasuredFilament[]
  /** What was measured of a filament with the fitted hotend. */
  of: (filamentId: string | null | undefined) => MeasuredFilament | null
  /** The same with every other hotend. */
  others: (filamentId: string | null | undefined) => MeasuredFilament[]
}

export function useMeasuredHere(): MeasuredHere {
  // Only the saved results, so a running measurement's progress redraws nothing here.
  const { supported, curves, flows, hotend } = usePrinter((s) => {
    const raw = s.status.vo_pressure_curve
    return { supported: raw?.supported === true, curves: raw?.curves, flows: raw?.flows, hotend: raw?.hotend }
  })
  return useMemo(() => {
    const { measured, all } = measureStatus({ curves, flows, hotend })
    return {
      known: supported || all.length > 0,
      measured,
      of: (id) => (id ? (measured.find((m) => m.id === id) ?? null) : null),
      others: (id) => (id ? all.filter((m) => m.id === id && !measured.includes(m)) : []),
    }
  }, [supported, curves, flows, hotend])
}
