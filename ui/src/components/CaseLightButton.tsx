import { LampCeiling } from 'lucide-react'
import { useKlippyReady, usePrinter } from '../state/printer'
import { CASE_LIGHT, useSwitchPin } from '../state/switch-pin'
import { t } from '../i18n'

/** The top bar's case light switch, on printers that have the light. */
export function CaseLightButton() {
  const has = usePrinter((s) => s.objects.includes(CASE_LIGHT))
  const ready = useKlippyReady()
  const { on, toggle } = useSwitchPin(CASE_LIGHT)
  if (!has) return null
  return (
    <button type="button" className={`iconbtn ${on ? 'text-accent-ink!' : ''}`} disabled={!ready} onClick={toggle} aria-label={t('home.outputs.case_light')} title={t('home.outputs.case_light')} aria-pressed={on}>
      <LampCeiling size={17} />
    </button>
  )
}
