import { SpoolGlyph } from '../Spool'
import { spoolLeft, type Spool } from './spoolman'

/** A spool of the printer's library or of Spoolman, drawn as the slots' spools are, as large as `size` allows. */
export function SpoolIcon({ spool, size = 44 }: { spool: Spool | null | undefined; size?: number }) {
  // Spoolman allows #RRGGBBAA; the glyph shades by the opaque color.
  const color = spool?.filament.colors?.[0]?.slice(0, 7) ?? null
  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden className="flex-none overflow-visible">
      {/* The glyph keeps room around the spool for the loaded slot's ring, which isn't drawn here. */}
      <SpoolGlyph slot={{ label: '', present: !!spool, color, reading: false }} cx={size / 2} cy={size / 2} r={size / 2 + 1} label={false} left={spoolLeft(spool)} />
    </svg>
  )
}
