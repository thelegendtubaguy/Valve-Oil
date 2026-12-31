// A filament's measured pressure curve: how far Klipper pushes the filament ahead at each flow, beside the straight line
// that one pressure advance value gives. While it prints, a dot runs along the curve at the flow being printed.
import { useId, useState, type PointerEvent } from 'react'
import { AxisText, PlacedTip, useChartPointer } from '../chart'
import { num } from '../../lib/json'
import { usePrinting } from '../../state/job'
import { usePrinter } from '../../state/printer'
import { t } from '../../i18n'
import { useWidth } from './common'
import { axisTicks, curveTop, extraAt, FILAMENT_AREA, lineAt, paAt, type Curve } from './curve-math'
import { draggedTo, type CurvePoint } from './curve-edit'
import { useTween } from './phase-anim'

const LEFT = 44
const RIGHT = 14
const TOP = 28
const BOTTOM = 38
const LINE = 'var(--accent-ink)'

/**
 * The flow being printed in mm³/s, or null while nothing prints. A travel move or retraction keeps the flow before it,
 * so what shows it doesn't blink out many times a second.
 */
export function useFlowNow(): number | null {
  const printing = usePrinting()
  const flow = usePrinter((s) => Math.round((num(s.status.motion_report?.live_extruder_velocity) ?? 0) * FILAMENT_AREA * 10) / 10)
  const [held, setHeld] = useState<number | null>(null)
  const next = !printing ? null : flow > 0 ? flow : held
  if (next !== held) setHeld(next)
  return next
}

/** Points along the curve from 0 to `top`, closer together at the start where it bends. */
const samples = (top: number) => Array.from({ length: 61 }, (_, i) => top * (i / 60) ** 2)
const path = (points: [number, number][]) => `M${points.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join('L')}`

function Fill({ id }: { id: string }) {
  return (
    <linearGradient id={id} x1="0" x2="0" y1="0" y2="1">
      <stop offset="0%" stopColor="var(--accent)" stopOpacity={0.42} />
      <stop offset="100%" stopColor="var(--accent)" stopOpacity={0.03} />
    </linearGradient>
  )
}

/** The flow being printed, on the curve. It moves by itself between two reports. */
function NowDot({ x, y }: { x: number; y: number }) {
  return (
    <g className="curve-now" style={{ transform: `translate(${x}px, ${y}px)` }}>
      <circle r={9} fill="var(--accent)" className="curve-pulse" />
      <circle r={5} fill="var(--accent)" stroke="var(--surface)" strokeWidth={2} />
    </g>
  )
}

/** A curve's points to drag, and what a drag sets one to. */
type Editing = { points: CurvePoint[]; onDrag: (at: number, text: string) => void }

export function CurveChart({ curve, pa, edited = false, editing, height = 270 }: {
  curve: Curve
  pa: number | null
  /** The operator changed what was measured. */
  edited?: boolean
  editing?: Editing
  height?: number
}) {
  const [wrap, width] = useWidth<HTMLDivElement>()
  const [hover, setHover] = useState<number | null>(null)
  // The point being dragged, and the chart's height in mm, which stays while a point is dragged.
  const [drag, setDrag] = useState<{ at: number; most: number } | null>(null)
  const id = useId()
  const [drawn] = useTween(1100, editing ? null : curve.extra.join())
  const now = useFlowNow()
  const top = curveTop(curve)
  const most = drag?.most ?? extraAt(curve, top) * (editing ? 1.25 : 1.08)
  const plotW = Math.max(80, width - LEFT - RIGHT)
  const plotH = height - TOP - BOTTOM
  const sx = (flow: number) => LEFT + (flow / top) * plotW
  const sy = (extra: number) => TOP + plotH * (1 - extra / most)
  const on = samples(top).map((f) => [sx(f), sy(extraAt(curve, f))] as [number, number])
  const measured = Math.min(top, curve.highest ?? top)
  const line = path(on)
  const single = pa != null && pa > 0 ? pa : null
  // Where one value's line leaves the plot, at its right or its top.
  const end = single != null ? Math.min(top, (most * FILAMENT_AREA) / single) : 0
  const pointer = useChartPointer((at) => {
    const flow = at ? ((at.x - LEFT) / plotW) * top : -1
    setHover(flow >= top * 0.01 && flow <= top * 1.02 ? Math.min(top, flow) : null)
  })
  const boxOf = (e: PointerEvent<SVGElement>) => (e.currentTarget.ownerSVGElement ?? e.currentTarget).getBoundingClientRect()
  const dragging = editing && {
    // Points at low flows are close together, so the nearest one is taken rather than the one on top.
    onPointerDown: (e: PointerEvent<SVGElement>) => {
      if (e.button) return
      const x = e.clientX - boxOf(e).left
      const near = editing.points.reduce((best, p) => (Math.abs(sx(p.flow) - x) < Math.abs(sx(best.flow) - x) ? p : best))
      e.currentTarget.setPointerCapture(e.pointerId)
      setDrag({ at: near.at, most })
      setHover(near.flow)
    },
    onPointerMove: (e: PointerEvent<SVGElement>) => {
      const point = editing.points.find((p) => p.at === drag?.at)
      if (!point) return
      e.stopPropagation()
      const y = Math.max(TOP, e.clientY - boxOf(e).top)
      editing.onDrag(point.at, draggedTo(point, most * (1 - (y - TOP) / plotH)))
    },
    onLostPointerCapture: () => setDrag(null),
  }
  return (
    <div className="grid gap-2">
      <div ref={wrap} className="relative min-w-0" style={{ height }}>
        <svg width={width} height={height} className="block touch-pan-y" role="img" aria-label={t('tune.filament.curve_chart')} {...pointer}>
          <defs>
            <Fill id={`${id}f`} />
            <clipPath id={`${id}c`}>
              <rect x={0} y={0} width={LEFT + plotW * drawn + (drawn === 1 ? RIGHT : 0)} height={height} />
            </clipPath>
            <clipPath id={`${id}m`}>
              <rect x={0} y={0} width={sx(measured)} height={height} />
            </clipPath>
            <clipPath id={`${id}b`}>
              <rect x={sx(measured)} y={0} width={width} height={height} />
            </clipPath>
          </defs>
          <AxisText x={2} y={11}>{t('tune.filament.axis_extra')}</AxisText>
          {axisTicks(most, 4).map((v) => (
            <g key={v}>
              <line x1={LEFT} x2={LEFT + plotW} y1={sy(v)} y2={sy(v)} stroke="var(--line)" />
              <AxisText x={LEFT - 8} y={sy(v) + 4} textAnchor="end">{v}</AxisText>
            </g>
          ))}
          {axisTicks(top, Math.max(3, Math.round(plotW / 90))).map((v) => (
            <AxisText key={v} x={sx(v)} y={height - BOTTOM + 16} textAnchor="middle">{v}</AxisText>
          ))}
          <AxisText x={LEFT + plotW / 2} y={height - 4} textAnchor="middle">{t('tune.filament.axis_flow')}</AxisText>
          {single != null && <path d={`M${sx(0)},${sy(0)}L${sx(end)},${sy(lineAt(single, end))}`} stroke="var(--ink-2)" strokeWidth={1.5} strokeDasharray="6 4" fill="none" />}
          <g clipPath={`url(#${id}c)`}>
            <path d={`${line}L${sx(top)},${sy(0)}L${sx(0)},${sy(0)}Z`} fill={`url(#${id}f)`} />
            <path d={line} fill="none" stroke={LINE} strokeWidth={2.5} strokeLinecap="round" clipPath={`url(#${id}m)`} />
            {/* Past the highest flow measured. */}
            <path d={line} fill="none" stroke={LINE} strokeWidth={2} strokeDasharray="2 5" strokeLinecap="round" clipPath={`url(#${id}b)`} />
            {curve.points.map(([flow, extra], i) => flow <= top && <circle key={i} cx={sx(flow)} cy={sy(extra)} r={editing ? 3 : 4} fill={editing ? 'var(--ink-3)' : LINE} stroke="var(--surface)" strokeWidth={editing ? 1 : 2} />)}
          </g>
          {hover != null && (
            <g>
              <line x1={sx(hover)} x2={sx(hover)} y1={TOP} y2={TOP + plotH} stroke="var(--line-strong)" />
              <circle cx={sx(hover)} cy={sy(extraAt(curve, hover))} r={5.5} fill={LINE} stroke="var(--surface)" strokeWidth={2} />
            </g>
          )}
          {now != null && now > 0 && <NowDot x={sx(Math.min(top, now))} y={sy(extraAt(curve, Math.min(top, now)))} />}
          {editing?.points.map((p) => (
            <g key={p.at} data-point={p.flow} className="cursor-ns-resize touch-none" {...dragging}>
              <circle cx={sx(p.flow)} cy={sy(p.extra)} r={18} fill="transparent" />
              <circle cx={sx(p.flow)} cy={sy(p.extra)} r={drag?.at === p.at ? 9 : 7} fill="var(--surface)" stroke={p.bad ? 'var(--red)' : LINE} strokeWidth={3} />
            </g>
          ))}
        </svg>
        {hover != null && (
          <PlacedTip from={sx(hover)} width={width} top={TOP}>
            <div className="num font-semibold">{t('tune.filament.at_flow', { flow: hover.toFixed(1) })}</div>
            <div className="num text-ink-2">{t('tune.filament.pushed', { mm: extraAt(curve, hover).toFixed(3) })}</div>
            {/* i18n-ignore: PA is pressure advance, which stays in English */}
            <div className="num text-ink-2">PA {paAt(curve, hover).toFixed(3)}</div>
          </PlacedTip>
        )}
      </div>
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-ink-2">
        <Key dashed={false}>{t(edited ? 'tune.filament.key_edited' : 'tune.filament.key_curve')}</Key>
        {single != null && <Key dashed>{t('tune.filament.key_single', { pa: single.toFixed(3) })}</Key>}
        {now != null && <span className="num ml-auto font-semibold text-accent-ink">{t('tune.filament.now', { flow: now.toFixed(1) })}</span>}
      </div>
    </div>
  )
}

function Key({ dashed, children }: { dashed: boolean; children: string }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <svg width={18} height={6} aria-hidden>
        <line x1={1} x2={17} y1={3} y2={3} stroke={dashed ? 'var(--ink-2)' : LINE} strokeWidth={dashed ? 1.5 : 2.5} strokeDasharray={dashed ? '5 3' : undefined} strokeLinecap="round" />
      </svg>
      {children}
    </span>
  )
}

/** The curve alone, as wide as its place, with the flow being printed on it when it's in use. */
export function CurveSpark({ curve, live = false, height = 44, className = '' }: { curve: Curve; live?: boolean; height?: number; className?: string }) {
  const [wrap, width] = useWidth<HTMLDivElement>()
  const id = useId()
  const now = useFlowNow()
  const top = curveTop(curve)
  const most = extraAt(curve, top)
  const room = 7
  const sx = (flow: number) => room + (flow / top) * Math.max(1, width - 2 * room)
  const sy = (extra: number) => height - 2 - (extra / most) * (height - 2 - room)
  const line = path(samples(top).map((f) => [sx(f), sy(extraAt(curve, f))]))
  const at = live && now != null ? Math.min(top, now) : 0
  return (
    <div ref={wrap} className={`min-w-0 ${className}`} style={{ height }} aria-hidden>
      <svg width={width} height={height} className="block overflow-visible">
        <defs>
          <Fill id={id} />
        </defs>
        <path d={`${line}L${sx(top)},${height}L${sx(0)},${height}Z`} fill={`url(#${id})`} />
        <path d={line} fill="none" stroke={LINE} strokeWidth={2} strokeLinecap="round" />
        {at > 0 && <NowDot x={sx(at)} y={sy(extraAt(curve, at))} />}
      </svg>
    </div>
  )
}
