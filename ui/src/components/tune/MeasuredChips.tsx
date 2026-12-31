import { lazy, Suspense, useState, type ReactNode } from 'react'
import { Pencil, Spline, Waves } from 'lucide-react'
import { t } from '../../i18n'
import { Segmented } from '../ui'
import type { MeasuredFlow } from './filament-measure'
import { hotendName } from './hotend'
import { useHotends } from './HotendChoice'
import type { MeasuredHere } from './use-measured'

const MeasuredDialog = lazy(() => import('./MeasuredDialog').then((m) => ({ default: m.MeasuredDialog })))

export const flowText = (m: MeasuredFlow) => `${m.least ? '≥ ' : ''}${m.flow} mm³/s`

/**
 * What this printer has measured of a filament with the fitted hotend, as chips beside its name, and how many other
 * hotends it was measured with. One that wasn't measured says so where `missing` asks, such as for a filament in one of
 * the printer's slots. With `edit` they open its editor, for every hotend it was measured with.
 */
export function MeasuredChips({ here, filament, missing, edit = false }: { here: MeasuredHere; filament: string | null | undefined; missing: boolean; edit?: boolean }) {
  const own = here.of(filament)
  const others = here.others(filament)
  const { all } = useHotends()
  const [editing, setEditing] = useState<string | null>(null)
  if (!here.known || !filament) return null
  const nameOf = (id: string | null) => {
    const hotend = all.find((h) => h.id === id)
    return hotend ? hotendName(hotend) : String(id)
  }
  const chips = (
    <>
      {own?.advance ? (
        <Chip accent title={t('tune.filament.measured_here')}>
          <Spline size={12} /> {t('tune.filament.has_curve')}
        </Chip>
      ) : (
        missing && <span className="chip text-ink-3" title={t('tune.filament.not_here')}><Spline size={12} /> {t('tune.filament.no_curve')}</span>
      )}
      {own?.flow && (
        <Chip title={t('tune.help.max_flow.title')}>
          <Waves size={12} /> {flowText(own.flow)}
        </Chip>
      )}
      {others.length > 0 && (
        <span className="chip text-ink-3" title={others.map((m) => nameOf(m.hotend)).join(', ')}>
          {t('tune.hotend.others', { count: others.length })}
        </span>
      )}
    </>
  )
  const each = [...(own ? [own] : []), ...others]
  if (!edit || !each.length) return chips
  const open = editing != null ? each.find((m) => String(m.hotend) === editing) : undefined
  return (
    <>
      <button type="button" className="group -my-1 inline-flex min-h-7 flex-wrap items-center gap-1.5 rounded-lg border-0 bg-transparent px-0 py-1 text-left text-ink-3 hover:text-ink" title={t('tune.filament.edit')} onClick={() => setEditing(String(each[0].hotend))}>
        {chips}
        <Pencil size={13} className="flex-none" />
      </button>
      {open && (
        <Suspense fallback={null}>
          <MeasuredDialog
            key={open.hotend}
            filament={open}
            onClose={() => setEditing(null)}
            hotends={
              each.length > 1 && (
                <div className="min-w-0">
                  <Segmented value={String(open.hotend)} label={t('tune.hotend.title')} onChange={setEditing} options={each.map((m) => ({ value: String(m.hotend), label: nameOf(m.hotend) }))} />
                </div>
              )
            }
          />
        </Suspense>
      )}
    </>
  )
}

const Chip = ({ accent = false, title, children }: { accent?: boolean; title: string; children: ReactNode }) => (
  <span className={`chip ${accent ? 'tone-accent' : 'num'}`} title={title}>
    {children}
  </span>
)
