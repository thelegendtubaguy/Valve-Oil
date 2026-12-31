// What Home, the queue, and the print dialog share of a queued print: its picture, its slots, and the warnings.
import type { ReactNode } from 'react'
import { Layers, TriangleAlert } from 'lucide-react'
import { DrawnSlotSpool } from '../spoolman/DrawnSlotSpool'
import { Spool } from '../Spool'
import { brandedName } from '../box/filament-choices'
import { QIDI_BOX_EXTERNAL_SLOT, qidiBoxSlotLabel } from '../../qidi/qidi-box'
import { useBox } from '../../state/box'
import { thumbnailUrl, type FileMeta } from '../../state/files'
import type { PairedPrinter } from '../../state/peers-model'
import { filamentName, plateLabel, type QueuedPrint } from '../../state/print-queue'
import { fmtDuration, fmtWeight } from '../../lib/format'
import { t } from '../../i18n'

export const Copies = ({ n }: { n: number }) => (n > 1 ? <span className="num ml-1.5 flex-none text-ink-3">×{n}</span> : null)

/** The plate of a file with several, beside its name, where a long name can't push it out. */
export const PlateOf = ({ n }: { n: number | null | undefined }) => (n != null ? <span className="ml-1.5 flex-none text-ink-3">{plateLabel(n)}</span> : null)

/** "4 h 46 m · 122 g", as far as the file says. */
export const timeAndGrams = (meta: FileMeta | null | undefined) => [
  ...(meta?.estimated_time ? [fmtDuration(meta.estimated_time)] : []),
  ...(meta?.filament_weight_total ? [fmtWeight(Math.round(meta.filament_weight_total))] : []),
]

export const PrinterSwatch = ({ printer }: { printer: PairedPrinter }) => <i className="swatch" style={{ background: printer.color ?? 'var(--ink-3)' }} />

/** A file's picture in a square of `size` pixels. */
export const QueueThumb = ({ file, meta, size }: { file: string; meta: FileMeta | null | undefined; size: number }) => <Picture src={thumbnailUrl(file, meta ?? null, size * 2)} size={size} />

export function Picture({ src, size }: { src: string | null; size: number }) {
  return (
    <span className="well grid flex-none place-items-center overflow-hidden rounded-lg" style={{ width: size, height: size }}>
      {src ? <img src={src} alt="" className="h-[90%] w-[90%] object-contain" /> : <Layers size={Math.min(28, size / 2)} className="text-ink-3" />}
    </span>
  )
}

/** The slot each of a print's filaments comes from, as it is now, or the filament that isn't loaded. */
export function QueueSlots({ entry, names }: { entry: QueuedPrint; names?: boolean }) {
  const box = useBox()
  return (
    <span className="flex flex-wrap gap-x-3 gap-y-1">
      {Object.entries(entry.slots).map(([key, slot]) => {
        const tool = Number(key)
        const filament = entry.filaments[tool]
        const held = slot == null || entry.missing.includes(tool) ? null : box.slots.find((s) => s.index === slot)
        const name = held?.name ? brandedName(held.vendor, held.name) : filamentName(filament)
        return (
          <span key={key} className="inline-flex items-center gap-1.5 text-[13px] font-semibold">
            {held ? <DrawnSlotSpool index={held.index} slot={held} size={24} label={false} /> : <Spool slot={{ label: '', present: true, colors: filament?.colors ?? [], gradient: false, reading: false }} size={24} label={false} />}
            {held ? (held.index === QIDI_BOX_EXTERNAL_SLOT ? t('box.external_spool') : qidiBoxSlotLabel(held.index)) : <TriangleAlert size={14} className="text-warn" />}
            {(names || !held) && name && <span className="font-medium text-ink-3">{name}</span>}
          </span>
        )
      })}
    </span>
  )
}

/** A filament that isn't in a slot here. */
export const FilamentSpool = ({ colors, name }: { colors: string[]; name: string }) => (
  <span className="inline-flex items-center gap-1.5 text-[13px] font-medium text-ink-3">
    <Spool slot={{ label: '', present: true, colors, gradient: false, reading: false }} size={24} label={false} />
    {name}
  </span>
)

/** A warning about a print's filament, with what the operator can do about it. */
export function QueueWarning({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex items-center gap-2.5 rounded-xl bg-warn-tint px-3 py-2 text-[13px]">
      <TriangleAlert size={16} className="flex-none text-warn" />
      <span className="min-w-0 flex-1">{children}</span>
      {action}
    </div>
  )
}
