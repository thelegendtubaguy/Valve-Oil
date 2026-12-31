import { t } from '../../i18n'
import { useJobActive } from '../../state/job'
import { usePrinter } from '../../state/printer'
import { send } from '../control/common'
import { confirm } from '../ui'
import { removeMeasured } from './filament-measure'
import { hotendName } from './hotend'
import { useHotends } from './HotendChoice'
import type { MeasuredHere } from './use-measured'

/**
 * Clears what this printer measured of a filament with the fitted hotend, beside its chips. Like Tune's Remove, it shows only while nothing
 * prints, runs, or measures.
 */
export function ClearMeasured({ here, filament }: { here: MeasuredHere; filament: string | null | undefined }) {
  const active = useJobActive()
  const free = usePrinter((s) => s.conn === 'open' && s.klippy === 'ready' && s.status.idle_timeout?.state !== 'Printing' && s.status.vo_pressure_curve?.running !== true)
  const own = here.of(filament)
  const { fitted } = useHotends()
  if (!own || active || !free) return null
  const clear = async () => {
    if (await confirm({ title: t('tune.filament.clear_title'), body: t('tune.filament.clear_body', { name: own.name, hotend: fitted ? hotendName(fitted) : '' }), confirm: t('tune.mesh.clear'), danger: true })) send(removeMeasured(own))
  }
  return (
    <button type="button" className="inline-flex min-h-7 items-center rounded-lg border-0 bg-transparent px-1.5 text-[12.5px] font-semibold text-ink hover:bg-hover" title={t('tune.filament.clear')} aria-label={t('tune.filament.clear')} onClick={clear}>
      {t('tune.mesh.clear')}
    </button>
  )
}
