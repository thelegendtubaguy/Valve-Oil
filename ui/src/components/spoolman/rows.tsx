// The rows of a list of spools to choose from: Spool selection's and the printer's library's.
import { useRef, type ReactNode } from 'react'
import { Choices } from '../ui'
import { useScrollEdges } from '../../lib/browser'
import { fmtAgo } from '../../lib/format'
import { qidiBoxSlotLabel } from '../../state/box'
import { usePrinterNames } from '../../state/peers'
import { t } from '../../i18n'
import { SpoolIcon } from './SpoolIcon'
import { loadedOn, onlyThere, spoolNumber, type Spool } from './spoolman'

/**
 * Shown when there are no rows to choose from. Each case has its own next step, as on the VO screen's spool page.
 */
export function NoRows({ icon, title, detail, action }: { icon?: ReactNode; title: string; detail?: string | null; action?: { label: string; icon: ReactNode; run: () => void } | null }) {
  return (
    <div className="grid justify-items-center gap-2 rounded-lg border border-dashed border-line-strong px-5 py-6 text-center">
      {icon}
      <span className="font-semibold text-ink">{title}</span>
      {detail && <span className="text-[12.5px] text-ink-2">{detail}</span>}
      {action && (
        <button type="button" className="btn mt-1" onClick={action.run}>
          {action.icon}
          {action.label}
        </button>
      )}
    </div>
  )
}

/** The material chips, in one line that scrolls sideways on a phone. Null is every material. */
export function MaterialChips({ materials, value, onChange }: { materials: string[]; value: string | null; onChange: (material: string | null) => void }) {
  const ref = useRef<HTMLDivElement>(null)
  useScrollEdges(ref)
  return (
    <div ref={ref} className="mt-1 py-1 max-sm:overflow-x-auto max-sm:[scrollbar-width:none] max-sm:[&>div]:w-max max-sm:[&>div]:flex-nowrap">
      <Choices<string> value={value ?? ''} onChange={(v) => onChange(v || null)} options={[{ value: '', label: t('spoolman.select.all_materials') }, ...materials.map((m) => ({ value: m, label: m }))]} />
    </div>
  )
}

/** A spool, with the slot that has it and what's left on it (`amount`), as on the VO screen. */
export function SpoolRow({ spool, name = spool.filament_name, amount, badges, current = false, slot, disabled, onClick }: { spool: Spool; name?: string; amount: ReactNode; badges?: ReactNode; current?: boolean; slot: number | null; disabled: boolean; onClick: () => void }) {
  const nameOf = usePrinterNames()
  const at = loadedOn(spool, nameOf)
  const there = onlyThere(spool)
  const details = there ? [spool.filament.material] : [spoolNumber(spool, nameOf), spool.filament.material, spool.location, spool.last_used ? t('spoolman.select.last_used', { ago: fmtAgo(spool.last_used / 1000) }) : t('spoolman.select.never_used')].filter(Boolean)
  return (
    <button
      type="button"
      aria-current={current || undefined}
      disabled={disabled || there}
      onClick={onClick}
      className={`grid w-full min-w-0 grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3 rounded-xl border-0 px-2.5 py-2 text-left text-ink ${current ? 'bg-accent-tint shadow-[inset_0_0_0_1px_var(--accent)]' : 'bg-transparent enabled:hover:bg-hover'}`}
    >
      {/* On a phone the filament left goes under the name, which gets the row's width. */}
      <span className="flex max-sm:row-span-2">
        <SpoolIcon spool={spool} size={40} />
      </span>
      <span className="min-w-0 max-sm:col-span-2">
        <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <span className="min-w-0 font-semibold [overflow-wrap:anywhere]">{name}</span>
          {slot != null && <span className={`pill pill-xs ${current ? 'tone-accent' : 'border border-line'}`}>{qidiBoxSlotLabel(slot)}</span>}
          {at && <span className="pill pill-xs border border-line">{at}</span>}
          {badges}
        </span>
        <span className="block truncate text-[12px] text-ink-3">
          {details.join(' · ')}
          {spool.comment && ` · ${spool.comment}`}
        </span>
      </span>
      <span className="num text-[12.5px] text-ink-3 max-sm:col-start-2 sm:text-right">
        {amount}
      </span>
    </button>
  )
}
