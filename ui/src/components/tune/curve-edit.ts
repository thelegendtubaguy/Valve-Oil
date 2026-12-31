// Editing a pressure curve's points: each measured flow has one, set as the pressure advance value there. Klipper takes
// a curve only where a higher flow pushes the filament further ahead, so a point stays between its neighbors. The flows
// below and above the points follow the nearest one, which keeps the curve's shape there.
import { FILAMENT_AREA, type Curve } from './curve-math'

/** `at` is its place in the curve. `bad` is a typed value outside `min` to `max`, which are what the neighbors leave. */
export type CurvePoint = { at: number; flow: number; extra: number; text: string; min: number; max: number; bad: boolean }
/** What's typed for each point, by its place in the curve. */
export type TypedPoints = Readonly<Record<number, string>>

// The steps of a value, and the most filament Klipper pushes ahead (MAX_CURVE_EXTRA in klipper/klippy/kinematics/extruder.py).
const STEP = 1000
const MOST_EXTRA = 5
// Slower than this a point is only worked out from the others.
const SLOWEST = 1

const speed = (flow: number) => flow / FILAMENT_AREA

function typedValue(text: string | undefined): number | null {
  if (text == null || !text.trim()) return null
  const value = Number(text.trim().replace(',', '.'))
  return Number.isFinite(value) && value > 0 ? value : null
}

/** The curve's points with what's typed for them, and the filament pushed ahead at every flow of the curve then. */
export function editCurve({ flow, extra: saved, highest }: Curve, typed: TypedPoints): { points: CurvePoint[]; extra: number[] } {
  const places = flow.flatMap((f, i) => (f >= SLOWEST && f <= (highest ?? Infinity) ? [i] : []))
  if (!places.length) return { points: [], extra: saved }
  const [first, last] = [places[0], places[places.length - 1]]
  const own = (i: number) => {
    const value = typedValue(typed[i])
    return value == null ? saved[i] : value * speed(flow[i])
  }
  const extra = flow.map((_, i) => (i < first ? (saved[i] * own(first)) / saved[first] : i > last ? (saved[i] * own(last)) / saved[last] : own(i)))
  const points = places.map((i) => {
    const most = i < last ? own(i + 1) / speed(flow[i]) : (MOST_EXTRA * saved[last]) / saved[saved.length - 1] / speed(flow[i])
    const min = ((i > first ? Math.floor((own(i - 1) / speed(flow[i])) * STEP + 1e-6) : 0) + 1) / STEP
    const max = (Math.ceil(most * STEP - 1e-6) - 1) / STEP
    const value = typedValue(typed[i])
    return { at: i, flow: flow[i], extra: own(i), text: typed[i] ?? (saved[i] / speed(flow[i])).toFixed(3), min, max, bad: typed[i] != null && (value == null || value < min || value > max) }
  })
  return { points, extra }
}

/** The value for a point dragged to `extra` mm pushed ahead, no further than its neighbors leave it. */
export const draggedTo = ({ flow, min, max }: CurvePoint, extra: number) => Math.min(max, Math.max(min, extra / speed(flow))).toFixed(3)
