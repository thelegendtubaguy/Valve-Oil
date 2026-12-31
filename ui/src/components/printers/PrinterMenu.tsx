// The printers to go to: the menu in the top bar, and the list on the page of one that isn't answering.
import { Check, ChevronDown } from 'lucide-react'
import { MenuButton, SectionLabel } from '../ui'
import { openPrinter, useMenu, type MenuPrinter } from '../../state/peers'
import { pageHostname } from '../../lib/page'
import { t } from '../../i18n'

/** What a printer does, when it isn't just ready. */
export function printerState({ online, state, progress }: Pick<MenuPrinter, 'online' | 'state' | 'progress'>): string | null {
  if (!online) return t('printers.not_answering')
  if (state === 'printing') return progress == null ? t('common.printing') : t('app.status.printing', { pct: Math.floor(progress * 100) })
  if (state === 'paused') return t('common.paused')
  return state === 'klipper' ? t('app.klippy.stopped') : null
}

/** A printer's color, name, and state, with its address when another has the same name. */
export function PrinterLine({ printer, printers }: { printer: MenuPrinter; printers: MenuPrinter[] }) {
  const state = printerState(printer)
  const twin = printers.some((p) => p.id !== printer.id && p.name === printer.name)
  return (
    <>
      <i className="swatch" style={{ background: printer.color ?? 'var(--ink-3)' }} />
      <span className="min-w-0 flex-1 truncate">
        {printer.name}
        {twin && <span className="num ml-2 text-[12px] font-medium text-ink-3">{printer.address || pageHostname()}</span>}
      </span>
      {state && <span className="num flex-none pl-3 text-[12.5px] font-medium text-ink-3">{state}</span>}
    </>
  )
}

export function PrinterMenu({ name, printers, shown }: { name: string; printers: MenuPrinter[]; shown: string | null }) {
  return (
    <MenuButton
      align="left"
      label={`${t('printers.choose')}, ${name}`}
      title={t('printers.choose')}
      className="-ml-1.5 flex h-8 max-w-[calc(100%+6px)] items-center gap-1 rounded-lg border-0 bg-transparent px-1.5 font-semibold text-ink-2 hover:bg-hover hover:text-ink"
      menuClassName="min-w-[220px]"
      button={
        <>
          <span className="max-w-[min(16rem,60vw)] truncate">{name}</span>
          <ChevronDown size={15} className="flex-none" />
        </>
      }
      items={printers.map((p) => ({
        current: p.id === shown,
        label: (
          <>
            <PrinterLine printer={p} printers={printers} />
            {p.id === shown && <Check size={15} className="flex-none text-accent-ink" />}
          </>
        ),
        onSelect: () => p.id !== shown && openPrinter(p.id),
      }))}
    />
  )
}

/** The paired printers besides the one shown, to go on with. */
export function OtherPrinters() {
  const { printers, shown } = useMenu()
  const others = printers.filter((p) => p.id !== shown)
  if (!others.length) return null
  return (
    <div className="mt-3 grid w-full max-w-[360px] gap-1.5">
      <SectionLabel>{t('printers.others')}</SectionLabel>
      {others.map((p) => (
        <button key={p.id} type="button" className="link-row font-semibold" onClick={() => openPrinter(p.id)}>
          <PrinterLine printer={p} printers={printers} />
        </button>
      ))}
    </div>
  )
}
