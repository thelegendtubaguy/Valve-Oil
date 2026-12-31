// A filament's pressure curve for the charts: how far Klipper pushes the filament ahead at each flow, and the pressure
// advance value that comes to. The curve is a power of the flow (installer/klipper/extras/pressure_curve_fit.py), so
// between its points it's a straight line on two log scales.

/** 1.75 mm filament's cross-section in mm², which turns a flow in mm³/s into filament in mm/s. */
export const FILAMENT_AREA = Math.PI * 0.875 ** 2

export type Curve = {
  flow: number[]
  extra: number[]
  /** The highest flow measured. The curve carries on past it. */
  highest: number | null
  /** What was measured, [flow, mm pushed ahead]. */
  points: [number, number][]
}
/** One flow of a measurement: the force soon after it began, when that was taken, and at its end, as shares of the force limit. */
export type ForceStep = { flow: number; early: number | null; force: number }

/** The filament pushed ahead at a flow, in mm. */
export function extraAt({ flow, extra }: Pick<Curve, 'flow' | 'extra'>, at: number): number {
  if (at <= 0 || flow.length < 2) return 0
  let i = flow.findIndex((f) => f >= at)
  i = i < 0 ? flow.length - 1 : Math.max(1, i)
  const [f0, f1, e0, e1] = [flow[i - 1], flow[i], extra[i - 1], extra[i]]
  return e0 * (at / f0) ** (Math.log(e1 / e0) / Math.log(f1 / f0))
}

/** The one pressure advance value that pushes as far ahead at this flow. */
export const paAt = (curve: Pick<Curve, 'flow' | 'extra'>, at: number) => (at > 0 ? extraAt(curve, at) / (at / FILAMENT_AREA) : 0)

/** How far one pressure advance value pushes ahead at a flow, in mm. */
export const lineAt = (pa: number, at: number) => (pa * at) / FILAMENT_AREA

/** Where the flow axis ends: a little past the highest flow measured, and never past the curve. */
export const curveTop = ({ flow, highest }: Curve) => Math.min(flow[flow.length - 1], Math.ceil((highest ?? flow[flow.length - 1]) * 1.25))

/** Round steps for an axis from 0 to `top`, about `count` of them. */
export function axisTicks(top: number, count: number): number[] {
  if (!(top > 0)) return [0]
  const raw = top / count
  const unit = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 5, 10].map((k) => k * unit).find((s) => s >= raw) ?? raw
  return Array.from({ length: Math.floor(top / step + 1e-6) + 1 }, (_, i) => Number((i * step).toPrecision(6)))
}

/** Slow, middle, and fast flows to name a value at, all of them measured. */
export function sampleFlows({ flow, highest }: Curve): number[] {
  const within = flow.filter((f) => f >= 1 && f <= (highest ?? Infinity))
  if (within.length <= 3) return within
  return [within[1], within[Math.floor((within.length + 1) / 2)], within[within.length - 1]]
}

/** Why a flow didn't hold: the extruder slipped, the force reached the limit, or it kept climbing. */
export function stepEnd(steps: ForceStep[], i: number): 'slipped' | 'limit' | 'climbed' {
  if (steps[i].force >= 1) return 'limit'
  return i > 0 && steps[i].force <= steps[i - 1].force ? 'slipped' : 'climbed'
}
