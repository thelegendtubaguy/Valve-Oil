import { useId, type SVGProps } from 'react'
import { qidiColorNearBackground } from '../qidi/qidi-box'
import type { QidiBoxSlot } from '../state/box'
import { t } from '../i18n'

const isDark = () => document.documentElement.classList.contains('dark')

type Slot = Pick<QidiBoxSlot, 'label' | 'present' | 'colors' | 'gradient' | 'reading'>

/**
 * Where a spool's colors go from its hub to its rim, the main one outside: each a ring of its own, or blending into the
 * next. The filament left goes round the spool, so an emptier one still shows them all. The VO screen's draw_spool draws
 * the same.
 */
function rings({ colors, gradient }: Pick<Slot, 'colors' | 'gradient'>, hub: number) {
  const inward = [...colors].reverse()
  const at = (part: number) => hub + (1 - hub) * part
  return gradient
    ? inward.map((color, i) => ({ color, offset: at(i / (inward.length - 1)) }))
    : inward.flatMap((color, i) => [{ color, offset: at(i / inward.length) }, { color, offset: at((i + 1) / inward.length) }])
}

/**
 * How far round a spool the filament goes, from 12 o'clock clockwise in degrees: all the way on a full one and to 6 on
 * one half full. It never goes less than a fifth of the way, so the color can be told on an empty spool too. One whose
 * use isn't known is full. The VO screen draws spools by the same rule (draw_spool).
 */
export const filamentAngle = (left: number | null | undefined) => Math.min(1, Math.max(left ?? 1, 0.2)) * 360

/** An arc of radius `r` about (cx, cy), from 12 o'clock clockwise to `angle`, or back from there. */
function arc(cx: number, cy: number, r: number, angle: number, back = false) {
  const end = (angle * Math.PI) / 180
  const top = `${cx} ${cy - r}`
  const at = `${cx + r * Math.sin(end)} ${cy - r * Math.cos(end)}`
  const [from, to] = back ? [at, top] : [top, at]
  return `${from} A${r} ${r} 0 ${angle > 180 ? 1 : 0} ${back ? 0 : 1} ${to}`
}

/** A spool drawn at (cx, cy) inside an SVG: the filament `left` on it (0 to 1) in its colors, winding rings, and the slot label on the hub. */
export function SpoolGlyph({ slot, cx, cy, r, loaded, label = true, left }: { slot: Slot; cx: number; cy: number; r: number; loaded?: boolean; label?: boolean; left?: number | null }) {
  const gid = useId()
  const fs = Math.max(8, Math.round(r * 0.42))
  const text = (weight: number, fill: string) =>
    label && (
      <text x={cx} y={cy + fs * 0.36} textAnchor="middle" fontSize={fs} fontWeight={weight} fill={fill}>
        {slot.label}
      </text>
    )
  if (!slot.present || !slot.colors.length) {
    return (
      <g>
        <circle cx={cx} cy={cy} r={r - 2} fill="none" stroke={slot.present ? 'var(--ink-3)' : 'var(--line-strong)'} strokeWidth={1.5} strokeDasharray={slot.present ? undefined : '4 4'} />
        {text(650, 'var(--ink-3)')}
        {slot.reading && <ReadingRing cx={cx} cy={cy} r={r + 1} />}
      </g>
    )
  }
  const { colors } = slot
  const outline = colors.some((c) => qidiColorNearBackground(c, isDark()))
  const hub = r * 0.38
  const rim = r - 3
  const angle = filamentAngle(left)
  const full = angle === 360
  const wedge = `M${arc(cx, cy, rim, angle)} L${arc(cx, cy, hub, angle, true)}Z`
  // The filament's own shape, for its color and the highlight on it.
  const filament = (props: SVGProps<SVGCircleElement> & SVGProps<SVGPathElement>) => (full ? <circle cx={cx} cy={cy} r={rim} {...props} /> : <path d={wedge} {...props} />)
  return (
    <g>
      <defs>
        <radialGradient id={gid} gradientUnits="userSpaceOnUse" cx={cx - rim * 0.3} cy={cy - rim * 0.4} r={rim * 1.6}>
          <stop offset="0" stopColor="#fff" stopOpacity=".5" />
          <stop offset=".6" stopColor="#fff" stopOpacity="0" />
        </radialGradient>
        {colors.length > 1 && (
          <radialGradient id={`${gid}c`} gradientUnits="userSpaceOnUse" cx={cx} cy={cy} r={rim}>
            {rings(slot, hub / rim).map((stop, i) => <stop key={i} offset={stop.offset} stopColor={stop.color} />)}
          </radialGradient>
        )}
      </defs>
      {!full && <circle cx={cx} cy={cy} r={rim} fill="var(--surface)" stroke="var(--line-strong)" strokeWidth={1.5} />}
      {filament({ fill: colors.length > 1 ? `url(#${gid}c)` : colors[0], stroke: outline ? 'var(--ink-3)' : 'none', strokeWidth: outline ? 1.2 : 0, strokeLinejoin: 'round' })}
      {filament({ fill: `url(#${gid})`, opacity: 0.5 })}
      {[0, 1, 2, 3].map((i) => r * (0.44 + i * 0.11)).filter((at) => at < rim).map((at) => {
        // Dark on a light color, and light on a dark one.
        const under = colors[Math.min(colors.length - 1, Math.floor(((rim - at) / (rim - hub)) * colors.length))]
        const line = { fill: 'none', stroke: parseInt(under.slice(1), 16) > 0x999999 ? '#0002' : '#fff2' }
        return full ? <circle key={at} cx={cx} cy={cy} r={at} {...line} /> : <path key={at} d={`M${arc(cx, cy, at, angle)}`} {...line} />
      })}
      {full && <circle cx={cx} cy={cy} r={hub} fill="var(--surface)" />}
      {text(700, 'var(--ink)')}
      {loaded && <circle cx={cx} cy={cy} r={r + 1} fill="none" stroke="var(--accent)" strokeWidth={1.5} strokeDasharray="3 3" />}
      {slot.reading && <ReadingRing cx={cx} cy={cy} r={r + 1} />}
    </g>
  )
}

function ReadingRing({ cx, cy, r }: { cx: number; cy: number; r: number }) {
  return (
    <circle cx={cx} cy={cy} r={r} fill="none" stroke="var(--orange)" strokeWidth={2} strokeDasharray="9 6" className="spin" style={{ transformOrigin: `${cx}px ${cy}px` }}>
      <title>{t('box.spool.reading')}</title>
    </circle>
  )
}

export function Spool({ slot, size = 44, loaded, label, left, className = '' }: { slot: Slot; size?: number; loaded?: boolean; label?: boolean; left?: number | null; className?: string }) {
  const pad = 3
  return (
    <svg width={size + pad * 2} height={size + pad * 2} viewBox={`${-pad} ${-pad} ${size + pad * 2} ${size + pad * 2}`} aria-hidden className={`flex-none overflow-visible ${className}`}>
      <SpoolGlyph slot={slot} cx={size / 2} cy={size / 2} r={size / 2} loaded={loaded} label={label} left={left} />
    </svg>
  )
}
