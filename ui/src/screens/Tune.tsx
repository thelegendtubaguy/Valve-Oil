import { lazy, Suspense, useEffect } from 'react'
import { Loading, Segmented } from '../components/ui'
import { href, useSubPath } from '../lib/router'
import { registerObjects, useHasCommand, useObject, usePrinter } from '../state/printer'
import { useHasBed } from '../components/tune/bed-tools'
import { HomingStatus } from '../components/tune/HomingStatus'
import { SaveConfigNotice } from '../components/tune/SaveConfigNotice'
import { meshPreview } from '../components/tune/mesh'
import { tuneTab, tuneTabs, type TuneTab } from '../components/tune/tabs'
import { t } from '../i18n'

// Each tab loads when first opened. Motion lists Phase correction only on a printer whose X/Y drivers can use it.
const BedTab = lazy(() => import('../components/tune/BedTab').then((m) => ({ default: m.BedTab })))
const ProbeTab = lazy(() => import('../components/tune/ProbeTab').then((m) => ({ default: m.ProbeTab })))
const MotionPanel = lazy(() => import('../components/tune/motion/MotionPanel').then((m) => ({ default: m.MotionPanel })))

// Klipper's BED_SCREWS_ADJUST helper isn't in the app's default subscription.
registerObjects((name) => name === 'bed_screws')

export function TuneScreen() {
  const sub = useSubPath()[0]
  const has = { bed: useHasBed(), motion: usePrinter((s) => !!s.settings.resonance_tester) }
  const tab = tuneTab(sub, has)
  // The Smart 5's drivers have no angle to read, so the module reports it unsupported there.
  const phaseSupported = useObject('vo_phase_correction').supported !== false
  const phase = useHasCommand('VO_PHASE_CORRECTION_CALIBRATE') && phaseSupported
  const labels: Record<TuneTab, string> = { bed: t('tune.screen.tab_bed'), probe: t('tune.screen.tab_probe'), motion: t('tune.screen.tab_motion') }

  // A bed soak mesh shown in the Bed mesh card belongs to this screen.
  useEffect(() => () => meshPreview.set(null), [])

  return (
    <div className="grid min-w-0 grid-cols-1 gap-3.5">
      {/* Wide, the homing status sits between the title and the tabs. Narrower, the tabs join the title and the
          homing status takes the next row. */}
      <div className="page-head">
        <h1>{t('tune.screen.title')}</h1>
        <div className="max-2xl:order-last max-2xl:basis-full">
          <HomingStatus />
        </div>
        <div className="ml-auto">
          <Segmented label={t('tune.screen.title')} value={tab} options={tuneTabs(has).map((v) => ({ value: v, label: labels[v], href: href('tune', v) }))} />
        </div>
      </div>
      <SaveConfigNotice />
      <Suspense fallback={<Loading className="py-16" size={24} />}>
        {tab === 'bed' && <BedTab />}
        {tab === 'probe' && <ProbeTab />}
        {tab === 'motion' && <MotionPanel phase={phase} />}
      </Suspense>
    </div>
  )
}
