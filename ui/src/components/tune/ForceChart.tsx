// The force on the nozzle at each flow of a measurement, as a share of the force the printer stops at. The max flow test
// is columns up to the flow that didn't hold; while pressure advance is measured, each block is a dot as it comes in.
import { useId, useState } from 'react'
import { AxisText, PlacedTip, useChartPointer } from '../chart'
import { t, type MessageKey } from '../../i18n'
import { useWidth } from './common'
import { axisTicks, stepEnd, type ForceStep } from './curve-math'

const LEFT = 44
const RIGHT = 14
const TOP = 42
const BOTTOM = 38
const ENDS: Record<ReturnType<typeof stepEnd>, MessageKey> = { slipped: 'tune.filament.slipped', limit: 'tune.filament.at_limit', climbed: 'tune.filament.climbed' }

export function ForceChart({ steps, held, columns, height = 270 }: {
  steps: ForceStep[]
  /** The max flow found. A flow over it didn't hold. Null while it's still being measured. */
  held: number | null
  columns: boolean
  height?: number
}) {
  const [wrap, width] = useWidth<HTMLDivElement>()
  const [hover, setHover] = useState<number | null>(null)
  const id = useId()
  const plotW = Math.max(80, width - LEFT - RIGHT)
  const plotH = height - TOP - BOTTOM
  const last = Math.max(...steps.map((s) => s.flow), 0)
  // While it measures, there's room for the flows to come.
  const top = held == null ? Math.max(columns ? 24 : 16, last + 2) : last + 2
  const most = 1.08
  const sx = (flow: number) => LEFT + (flow / top) * plotW
  const sy = (force: number) => TOP + plotH * (1 - Math.min(most, force) / most)
  const bar = Math.min(24, (plotW / top) * 2 - 4)
  const pointer = useChartPointer((at) => {
    const near = at && steps.length ? steps.reduce((best, s, i) => (Math.abs(sx(s.flow) - at.x) < Math.abs(sx(steps[best].flow) - at.x) ? i : best), 0) : null
    setHover(near != null && at && Math.abs(sx(steps[near].flow) - at.x) < 28 ? near : null)
  })
  const shown = hover != null ? steps[hover] : null
  const failed = (s: ForceStep) => held != null && s.flow > held
  return (
    <div ref={wrap} className="relative min-w-0" style={{ height }}>
      <svg width={width} height={height} className="block touch-pan-y" role="img" aria-label={t('tune.filament.force_chart')} {...pointer}>
        <defs>
          {(['accent', 'red'] as const).map((color) => (
            <linearGradient key={color} id={`${id}${color}`} gradientUnits="userSpaceOnUse" x1="0" x2="0" y1={sy(1)} y2={sy(0)}>
              <stop offset="0%" stopColor={`var(--${color})`} />
              <stop offset="100%" stopColor={`var(--${color})`} stopOpacity={0.35} />
            </linearGradient>
          ))}
        </defs>
        <AxisText x={2} y={11}>{t('tune.filament.axis_force')}</AxisText>
        {[0, 0.25, 0.5, 0.75].map((v) => (
          <g key={v}>
            <line x1={LEFT} x2={LEFT + plotW} y1={sy(v)} y2={sy(v)} stroke="var(--line)" />
            <AxisText x={LEFT - 8} y={sy(v) + 4} textAnchor="end">{v * 100}%</AxisText>
          </g>
        ))}
        {axisTicks(top, Math.max(3, Math.round(plotW / 90))).map((v) => (
          <AxisText key={v} x={sx(v)} y={height - BOTTOM + 16} textAnchor="middle">{v}</AxisText>
        ))}
        <AxisText x={LEFT + plotW / 2} y={height - 4} textAnchor="middle">{t('tune.filament.axis_flow')}</AxisText>
        {steps.map((s, i) =>
          columns ? (
            <path key={s.flow} className="force-in" d={column(sx(s.flow) - bar / 2, sy(s.force), bar, sy(0))} fill={`url(#${id}${failed(s) ? 'red' : 'accent'})`} opacity={hover == null || hover === i ? 1 : 0.55} />
          ) : (
            <circle key={i} className="force-in" cx={sx(s.flow)} cy={sy(s.force)} r={hover === i ? 6 : 4.5} fill="var(--accent-ink)" stroke="var(--surface)" strokeWidth={2} />
          ),
        )}
        {columns && held != null && steps.filter((s) => s.flow === held).map((s) => (
          <text key="held" x={sx(s.flow)} y={sy(s.force) + 17} textAnchor="middle" fontSize={12} fontWeight={700} fill="var(--on-accent)" className="num">{s.flow}</text>
        ))}
        <line x1={LEFT} x2={LEFT + plotW} y1={sy(1)} y2={sy(1)} stroke="var(--ink-2)" strokeWidth={1.5} strokeDasharray="6 4" />
        <AxisText x={LEFT + 2} y={sy(1) - 6} fill="var(--ink-2)">{t('tune.filament.force_limit')}</AxisText>
      </svg>
      {shown && (
        <PlacedTip from={sx(shown.flow)} width={width} top={TOP + 8}>
          <div className="num font-semibold">{t('tune.filament.at_flow', { flow: shown.flow })}</div>
          <div className="num text-ink-2">{t('tune.filament.of_limit', { pct: Math.round(shown.force * 100) })}</div>
          {failed(shown) && <div className="font-semibold text-bad">{t(ENDS[stepEnd(steps, steps.indexOf(shown))])}</div>}
        </PlacedTip>
      )}
    </div>
  )
}

/** A column with a rounded top, standing on `floor`. */
function column(x: number, y: number, w: number, floor: number) {
  const r = Math.min(4, w / 2, Math.max(0, floor - y))
  return `M${x},${floor}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${floor}Z`
}
