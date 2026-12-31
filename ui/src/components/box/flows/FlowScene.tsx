// The path from the Box to the nozzle, with the filament where it was at one moment of a flow. The tube is drawn to
// scale, the slots' side and the toolhead aren't.
import { useState } from 'react'
import { useResize } from '../../../lib/resize'
import { qidiBoxSlotLabel } from '../../../qidi/qidi-box'
import { t } from '../../../i18n'
import { mm } from './labels'
import { EXTERNAL, TOOLHEAD_MM, type Moment, type Replay } from './replay'

const HEIGHT = 214
const MID = 92
/** The slots' colors where the record has none. */
const COLORS = ['var(--accent)', 'var(--series-1)']

export function FlowScene({ replay, moment }: { replay: Replay; moment: Moment }) {
  const [width, setWidth] = useState(720)
  const ref = useResize<HTMLDivElement>((el) => setWidth(el.clientWidth), [], true)
  const { flow, tube, behind, cutter } = replay
  const narrow = width < 560

  const left = narrow ? 34 : 48
  const hub = Math.round(width * (narrow ? 0.26 : 0.22))
  const sensor = Math.round(width * (narrow ? 0.66 : 0.74))
  const nozzle = width - (narrow ? 18 : 30)
  const xOf = (at: number) => (at <= tube ? hub + ((sensor - hub) * Math.max(0, at)) / tube : sensor + ((nozzle - sensor) * Math.min(at - tube, TOOLHEAD_MM)) / TOOLHEAD_MM)
  const cut = xOf(tube + cutter)

  // The external spool's filament joins the path in front of the toolhead, not at the hub.
  const lanes = replay.tracks.map(({ slot }, i) => {
    const alone = replay.tracks.length === 1
    const external = slot === EXTERNAL
    const y = external ? MID - 48 : alone ? MID : MID + (i === 0 ? -34 : 34)
    const joins = external ? sensor - (narrow ? 16 : 28) : hub
    const start = external ? joins - (narrow ? 46 : 90) : left
    const bend = (joins - start) * 0.55
    const filament = flow.filaments[slot]
    return { slot, y, joins, start, external, path: `M ${start} ${y} C ${start + bend} ${y}, ${joins - bend} ${MID}, ${joins} ${MID}`, color: filament?.color ?? COLORS[i % 2] }
  })
  const boxed = lanes.some((l) => !l.external)

  const running = moment.stop == null ? null : replay.stops[moment.stop]
  const shown = moment.ends.find((e) => e.slot === (running?.slot ?? moment.ends.at(-1)?.slot)) ?? moment.ends.at(-1)
  const shownLane = lanes.find((l) => l.slot === shown?.slot)
  const where = !shown || shownLane?.external ? null : shown.short ? t('flows.replay.short_of_sensor') : shown.at >= tube ? t('flows.replay.in_toolhead') : shown.at >= 0 ? t('flows.replay.past_hub', { mm: mm(shown.at) }) : t('flows.replay.behind_hub', { mm: mm(shown.at) })
  const tipX = !shown || !shownLane ? 0 : shown.at >= 0 ? xOf(shown.at) : left + (hub - left) * Math.max(0, 1 + shown.at / behind)

  const hubOn = moment.sensors.hub
  const toolheadOn = moment.sensors.toolhead
  const reading = (on: boolean | null) => (on == null ? '' : on ? t('flows.replay.filament_there') : t('flows.replay.clear'))
  const extruding = moment.move != null && moment.move.by !== 'slot'

  return (
    <div ref={ref} className="well min-w-0 overflow-hidden rounded-xl">
      <svg width={width} height={HEIGHT} role="img" aria-label={[where, `${t('flows.replay.hub')}: ${reading(hubOn)}`, `${t('flows.replay.sensor')}: ${reading(toolheadOn)}`].filter(Boolean).join('. ')} className="block">
        {/* The toolhead, behind the path. */}
        <path d={`M ${sensor - 14} ${MID - 34} H ${nozzle - 12} V ${MID - 12} L ${nozzle} ${MID - 4} V ${MID + 4} L ${nozzle - 12} ${MID + 12} V ${MID + 34} H ${sensor - 14} Z`} fill="var(--surface)" stroke="var(--line-strong)" strokeLinejoin="round" />

        {/* The empty path. */}
        <g fill="none" stroke="var(--line-strong)" strokeWidth={9} strokeLinecap="round">
          {lanes.map((l) => (
            <path key={l.slot} d={l.path} />
          ))}
          <path d={`M ${boxed ? hub : sensor - 14} ${MID} H ${nozzle - 6}`} />
        </g>
        <path d={`M ${boxed ? hub : sensor - 14} ${MID} H ${nozzle - 6}`} stroke="var(--canvas)" strokeWidth={6} strokeLinecap="round" />
        {lanes.map((l) => (
          <path key={l.slot} d={l.path} fill="none" stroke="var(--canvas)" strokeWidth={6} strokeLinecap="round" />
        ))}

        {/* Each slot's filament, with an edge so black and white ones show on either theme. */}
        {lanes.map((l) => {
          const at = moment.ends.find((e) => e.slot === l.slot)?.at ?? -behind
          const share = l.external ? 1 : Math.min(1, Math.max(0, 1 + at / behind))
          const end = xOf(at)
          return [6, 4].map((w) => (
            <g key={`${l.slot}-${w}`} fill="none" stroke={w === 6 ? 'var(--ink-3)' : l.color} strokeWidth={w} strokeLinecap="butt">
              {share > 0 && <path d={l.path} pathLength={1} strokeDasharray={`${share} 2`} />}
              {(l.external || at > 0) && end > l.joins && <path d={`M ${l.joins - 0.5} ${MID} H ${end}`} />}
            </g>
          ))
        })}

        {/* The slots. */}
        {lanes.map((l) => (
          <g key={l.slot}>
            <circle cx={l.start} cy={l.y} r={narrow ? 14 : 17} fill="var(--surface)" stroke="var(--ink-3)" strokeWidth={5} />
            <circle cx={l.start} cy={l.y} r={narrow ? 14 : 17} fill="none" stroke={l.color} strokeWidth={3} />
            <text x={l.external ? l.start - 24 : l.start} y={l.y + 4} textAnchor={l.external ? 'end' : 'middle'} fontSize={narrow ? 11 : 12.5} fontWeight={700} fill="var(--ink)">
              {l.external ? t('flows.replay.external') : qidiBoxSlotLabel(l.slot)}
            </text>
          </g>
        ))}

        {/* The hub and the toolhead's sensor, filled while filament is there. */}
        {boxed && <Sensor x={hub} on={hubOn} />}
        <Sensor x={sensor} on={toolheadOn} />

        {/* The extruder's gears, turning while it moves, and the cutter. */}
        {[-1, 1].map((side) => (
          <circle key={side} cx={(sensor + cut) / 2} cy={MID + side * 13} r={9} fill={extruding ? 'var(--accent-tint)' : 'var(--inset)'} stroke={extruding ? 'var(--accent)' : 'var(--line-strong)'} strokeWidth={1.5} strokeDasharray="3 2" />
        ))}
        <path d={`M ${cut} ${MID - 7} l -5 -14 h 10 Z`} fill={running?.name === 'cut' && moment.move ? 'var(--accent)' : 'var(--ink-3)'} />

        {/* Where the end is. */}
        {where && <Bubble x={tipX} width={width} text={where} />}

        {/* The parts' names and readings, and the tube's length. */}
        {boxed && <Label x={hub} name={t('flows.replay.hub')} value={reading(hubOn)} on={hubOn === true} />}
        <Label x={sensor} name={t('flows.replay.sensor')} value={reading(toolheadOn)} on={toolheadOn === true} />
        {!narrow && <Label x={(cut + nozzle) / 2} name={t('flows.replay.nozzle')} value="" on={false} />}
        {boxed && (
          <g>
            <path d={`M ${hub} ${HEIGHT - 26} v 8 M ${sensor} ${HEIGHT - 26} v 8 M ${hub} ${HEIGHT - 22} H ${sensor}`} stroke="var(--line-strong)" fill="none" />
            <Halo x={(hub + sensor) / 2} y={HEIGHT - 18} text={t(replay.measured ? 'flows.replay.tube' : 'flows.replay.tube_guess', { mm: mm(tube) })} />
          </g>
        )}
      </svg>
    </div>
  )
}

function Sensor({ x, on }: { x: number; on: boolean | null }) {
  return <rect x={x - 6} y={MID - 15} width={12} height={30} rx={4} fill={on ? 'var(--accent)' : 'var(--surface)'} fillOpacity={on ? 0.85 : 1} stroke={on ? 'var(--accent)' : 'var(--ink-3)'} strokeWidth={1.5} />
}

function Label({ x, name, value, on }: { x: number; name: string; value: string; on: boolean }) {
  return (
    <text x={x} textAnchor="middle" fontSize={11.5} fill="var(--ink-2)">
      <tspan x={x} y={MID + 54} fontWeight={650}>
        {name}
      </tspan>
      <tspan x={x} y={MID + 70} fill={on ? 'var(--accent-ink)' : 'var(--ink-3)'} fontWeight={600}>
        {value}
      </tspan>
    </text>
  )
}

/** A text over a line, on the background so the line doesn't run through it. */
function Halo({ x, y, text }: { x: number; y: number; text: string }) {
  return (
    <text x={x} y={y} textAnchor="middle" fontSize={12} fontWeight={650} className="num" fill="var(--ink-2)" stroke="var(--inset)" strokeWidth={8} paintOrder="stroke">
      {text}
    </text>
  )
}

function Bubble({ x, width, text }: { x: number; width: number; text: string }) {
  const half = text.length * 3.5 + 10
  const at = Math.min(width - half - 6, Math.max(half + 6, x))
  return (
    <g>
      <path d={`M ${x} ${MID - 8} V 36`} stroke="var(--ink-3)" strokeDasharray="2 3" />
      <rect x={at - half} y={12} width={half * 2} height={24} rx={7} fill="var(--surface)" stroke="var(--line-strong)" />
      <text x={at} y={28} textAnchor="middle" fontSize={12} fontWeight={650} fill="var(--ink)" className="num">
        {text}
      </text>
    </g>
  )
}
