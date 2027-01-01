import { t } from '../../i18n'
import { useKlippyReady } from '../../state/printer'
import { PlayIcon, PrintAlert } from './PrintAlert'

/**
 * On a print start paused because the toolhead holds the external spool's filament and the file
 * uses several filaments: print every filament from the external spool (RESUME, as from any client). The other answer is
 * the print card's own Cancel under it.
 */
export function StartSpoolChoice({ resuming, onResume }: { resuming: boolean; onResume: () => void }) {
  const ready = useKlippyReady()
  return (
    <PrintAlert title={t('home.spool_choice.title')} body={t('home.spool_choice.body')}>
      <button className="btn btn-primary h-auto min-h-9 min-w-0 py-1.5 whitespace-normal" disabled={resuming || !ready} onClick={onResume}>
        <PlayIcon busy={resuming} /> {t('home.spool_choice.external')}
      </button>
    </PrintAlert>
  )
}
