// The measurement a print makes of a filament it loads for the first time (vo_measure_new_filaments), on Home's print card.
import { useState } from 'react'
import { SkipForward } from 'lucide-react'
import { t } from '../../i18n'
import { client, useObject } from '../../state/printer'
import { Spinner } from '../ui'
import { attempt } from '../toast'
import { KIND_TEXT, MEASURE_STOP_METHOD, measureStatus, STAGE_TEXT } from '../tune/filament-measure'

export function MeasuringFilament() {
  const { running, filament, kind, stage, progress } = measureStatus(useObject('vo_pressure_curve'))
  const [skipping, setSkipping] = useState(false)
  // Ready for the next filament's.
  if (!running && skipping) setSkipping(false)
  if (!running) return null
  const skip = async () => {
    setSkipping(true)
    if (!(await attempt(() => client.call(MEASURE_STOP_METHOD)))) setSkipping(false)
  }
  return (
    <div className="grid gap-2.5 rounded-xl px-3 py-2.5 shadow-[inset_0_0_0_1px_var(--line)]">
      <div className="flex min-w-0 items-center gap-3">
        <span className="grid min-w-0 flex-1 gap-0.5">
          <b className="[overflow-wrap:anywhere]">{t('home.job.measuring_filament', { name: filament?.name ?? '' })}</b>
          <span className="text-[12.5px] text-ink-2">{[kind && t(KIND_TEXT[kind]), t(STAGE_TEXT[stage ?? 'measuring'])].filter(Boolean).join(' · ')}</span>
        </span>
        <button className="btn btn-sm" disabled={skipping} onClick={skip}>
          {skipping ? <Spinner size={12} /> : <SkipForward size={13} />} {t('home.job.measuring_skip')}
        </button>
      </div>
      <div className="bar live" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(progress * 100)}>
        <i style={{ width: `${progress * 100}%` }} />
      </div>
    </div>
  )
}
