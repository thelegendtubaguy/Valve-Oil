// The pictures of the two jobs: the toolhead on its rods from above, and the bed on its screws from the front. They
// follow the printer, and what it has covered turns from dull to amber. The VO screen draws the same shapes
// (rust/crates/vo-screen/src/screens/lubricate.rs).
import type { ReactNode } from 'react'

/** A stretch of an axis as fractions of its travel. */
export type Stretch = [from: number, to: number] | null

const INK = (n: number) => `color-mix(in srgb, var(--ink) ${n}%, var(--surface))`
const BODY = { fill: INK(22), stroke: INK(46), strokeWidth: 1.5 }
// The printer reports its position once a second, and the picture glides from one to the next in as long.
const GLIDE = { transition: 'transform 1s linear' }
const GROW = { transition: ['x', 'y', 'width', 'height'].map((side) => `${side} 1s linear`).join(', ') }

/** A rod or a screw from its middle line, along x or, with `up`, along y. */
function Rod({ x, y, length, width, up, film }: { x: number; y: number; length: number; width: number; up?: boolean; film: Stretch }) {
  const box = (from: number, size: number, across: number, thick: number) => (up ? { x: x - width / 2 + across, y: y + from, width: thick, height: size } : { x: x + from, y: y - width / 2 + across, width: size, height: thick })
  const from = film ? film[0] * length : 0
  const size = film ? (film[1] - film[0]) * length : 0
  return (
    <>
      <rect {...box(0, length, 0, width)} rx={width / 2} fill={INK(34)} />
      {film && (
        <>
          <rect {...box(from, size, 0, width)} rx={width / 2} fill="var(--accent)" style={GROW} />
          <rect {...box(from + 3, Math.max(0, size - 6), width * 0.22, width * 0.2)} rx={1} fill="#fff" opacity={0.7} style={GROW} />
        </>
      )}
    </>
  )
}

const Frame = ({ children }: { children: ReactNode }) => (
  <svg viewBox="0 0 440 224" className="mx-auto block w-full max-w-[440px]" aria-hidden>
    {children}
  </svg>
)

/** The toolhead at x and y, as fractions of each axis, with the printer's rear at the top. */
export function RodsView({ x, y, filmX, filmY }: { x: number; y: number; filmX: Stretch; filmY: Stretch }) {
  const [left, right, top, travel] = [60, 380, 46, 132]
  const across = { transform: `translateX(${x * 212}px)`, ...GLIDE }
  return (
    <Frame>
      {[left, right].map((rod) => (
        <Rod key={rod} up x={rod} y={top - 24} length={travel + 48} width={9} film={filmY && [(24 + (1 - filmY[1]) * travel) / (travel + 48), (24 + (1 - filmY[0]) * travel) / (travel + 48)]} />
      ))}
      <g style={{ transform: `translateY(${top + (1 - y) * travel}px)`, ...GLIDE }}>
        {[-11, 11].map((rod) => (
          <Rod key={rod} x={left + 17} y={rod} length={right - left - 34} width={8} film={filmX} />
        ))}
        {[left, right].map((rod) => (
          <rect key={rod} x={rod - 17} y={-23} width={34} height={46} rx={7} {...BODY} />
        ))}
        <g style={across}>
          <rect x={left + 25} y={-31} width={58} height={62} rx={9} {...BODY} />
          <circle cx={left + 54} r={13} fill="none" stroke={INK(48)} strokeWidth={1.5} />
          <circle cx={left + 54} r={3} fill={INK(60)} />
        </g>
      </g>
    </Frame>
  )
}

/** The bed at z, a fraction of its travel down from the nozzle. */
export function ScrewsView({ z, film }: { z: number; film: Stretch }) {
  const [top, travel] = [30, 158]
  return (
    <Frame>
      {[86, 354].map((x) => (
        <g key={x}>
          <Rod up x={x} y={top - 10} length={travel + 24} width={13} film={film && [(10 + film[0] * travel) / (travel + 24), (10 + film[1] * travel) / (travel + 24)]} />
          {Array.from({ length: 30 }, (_, i) => (
            <line key={i} x1={x - 7} x2={x + 7} y1={top - 5 + i * 6} y2={top - 8 + i * 6} stroke="var(--inset)" strokeWidth={1.7} />
          ))}
        </g>
      ))}
      <g style={{ transform: `translateY(${top + z * travel}px)`, ...GLIDE }}>
        {[86, 354].map((x) => (
          <rect key={x} x={x - 18} y={-3} width={36} height={20} rx={5} {...BODY} />
        ))}
        <rect x={104} width={232} height={13} rx={3} {...BODY} />
        <rect x={116} y={-8} width={208} height={8} rx={2} fill={INK(34)} />
      </g>
    </Frame>
  )
}
