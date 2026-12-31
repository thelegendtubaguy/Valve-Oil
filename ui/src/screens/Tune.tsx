import { lazy, Suspense, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { Loading, Segmented } from '../components/ui'
import { href, useSubPath } from '../lib/router'
import { useHasCommand, useObject, usePrinter } from '../state/printer'
import { useHasBed, useLeveling } from '../components/tune/bed-tools'
import { HomingStatus } from '../components/tune/HomingStatus'
import { SaveConfigNotice } from '../components/tune/SaveConfigNotice'
import { TuneCamera, useTuneCamera } from '../components/tune/TuneCamera'
import { meshPreview, MESH_CARD_ID } from '../components/tune/mesh'
import { SOAK_CARD_ID } from '../components/tune/bed-soak-format'
import { supportsCalibration } from '../components/tune/full-calibration'
import { chopperShown } from '../components/tune/chopper-tuning'
import { measureShown } from '../components/tune/filament-measure'
import { tuneTab, tuneTabs, type TuneTab } from '../components/tune/tabs'
import { DashboardPage, regionPage, type GridDefinition } from '../dashboard'
import { useMedia } from '../lib/browser'
import { SettingsRowTarget } from '../components/settings/common'
import { VoSettingCards } from '../components/settings/PrinterSettings'
import { VO_SETTING_PAGES } from '../state/vo-settings'
import { t } from '../i18n'
// Klipper's replies, which Tune reads its probe results, sweeps, and mesh points from, arrive through the console's store.
import '../components/console/store'

const MeshCard = lazy(() => import('../components/tune/BedMesh').then((m) => ({ default: m.MeshCard })))
const ProfilesCard = lazy(() => import('../components/tune/BedMesh').then((m) => ({ default: m.ProfilesCard })))
const LevelingCard = lazy(() => import('../components/tune/LevelingCard').then((m) => ({ default: m.LevelingCard })))
const BedSoakCard = lazy(() => import('../components/tune/BedSoakCard').then((m) => ({ default: m.BedSoakCard })))
const ProbeAccuracyCard = lazy(() => import('../components/tune/ProbeCards').then((m) => ({ default: m.ProbeAccuracyCard })))
const LoadCellCard = lazy(() => import('../components/tune/ProbeCards').then((m) => ({ default: m.LoadCellCard })))
const EndstopsCard = lazy(() => import('../components/tune/ProbeCards').then((m) => ({ default: m.EndstopsCard })))
const MotionPanel = lazy(() => import('../components/tune/motion/MotionPanel').then((m) => ({ default: m.MotionPanel })))
const FilamentCards = lazy(() => import('../components/tune/FilamentCards').then((m) => ({ default: m.FilamentCards })))
const SkewCard = lazy(() => import('../components/tune/SkewCard').then((m) => ({ default: m.SkewCard })))
const FullCalibration = lazy(() => import('../components/tune/FullCalibration').then((m) => ({ default: m.FullCalibration })))

type Region = { id: string; node: ReactNode; x?: number; span?: number }
const pending = (node: ReactNode) => <Suspense fallback={<Loading className="py-16" size={24} />}>{node}</Suspense>
/** The camera stays in view beside its tab's cards where it has its column to itself. Over cards it would hide them. */
export function layout(regions: Region[], columns: number): GridDefinition {
  const camera = regions.find((r) => r.id === 'camera')
  const alone = !regions.some((r) => r !== camera && r.x === camera?.x)
  return { mode: 'flow', columns, gap: 14, placements: regions.map(({ id, x, span }, y) => ({ id, x: columns === 1 ? 0 : (x ?? 0), y, width: columns === 1 ? 1 : (span ?? 1), sizing: 'intrinsic', sticky: id === 'camera' && columns > 1 && alone })) }
}

export function TuneScreen() {
  const [sub, row] = useSubPath()
  const has = { full: usePrinter(supportsCalibration), bed: useHasBed(), motion: usePrinter((s) => !!s.settings.resonance_tester), filament: usePrinter((s) => measureShown(s.status.vo_pressure_curve)), skew: usePrinter((s) => 'vo_skew' in s.status) }
  const tab = tuneTab(sub, has)
  const phaseSupported = useObject('vo_phase_correction').supported !== false
  const phase = useHasCommand('VO_PHASE_CORRECTION_CALIBRATE') && phaseSupported
  // Chopper tuning only where X and Y have TMC drivers with chopper registers: not on the Max 4 or the Smart 5.
  const chopper = chopperShown(useHasCommand('VO_CHOPPER_TUNING_CALIBRATE'), useObject('vo_chopper_tuning'))
  const labels: Record<TuneTab, string> = { full: t('tune.screen.tab_full'), bed: t('common.bed'), probe: t('tune.screen.tab_probe'), motion: t('motion.title'), filament: t('common.filament'), skew: t('tune.screen.tab_skew') }
  const hasMesh = usePrinter((s) => 'bed_mesh' in s.status)
  const hasSoak = usePrinter((s) => 'vo_bed_soak' in s.status)
  const leveling = useLeveling().any
  const probeAccuracy = useHasCommand('PROBE_ACCURACY')
  const centerAccuracy = useHasCommand('VO_PROBE_ACCURACY_CENTER')
  const accuracy = probeAccuracy || centerAccuracy
  const loadCell = useHasCommand('VO_TEST_PROBE')
  const camera = !!useTuneCamera()
  const wide = useMedia('(min-width: 1280px)')
  const savePending = !!useObject('configfile').save_config_pending
  useEffect(() => () => meshPreview.set(null), [])
  // A bed soak that runs leads Bed, with its progress and Stop, and keeps that place for its results until Bed closes.
  const soaking = usePrinter((s) => s.status.vo_bed_soak?.state === 'running')
  const [soakFirst, setSoakFirst] = useState(soaking)
  if (!soaking && soakFirst && tab !== 'bed') setSoakFirst(false)
  // The page follows the card to the top when the card is in view as the soak starts, as after its Start.
  const follow = useRef(false)
  useEffect(() => {
    if (!soaking) return
    const card = document.getElementById(SOAK_CARD_ID)?.getBoundingClientRect()
    follow.current = !!card && card.top < window.innerHeight && card.bottom > 0
    setSoakFirst(true)
  }, [soaking])
  useLayoutEffect(() => {
    if (soakFirst && follow.current) document.getElementById(SOAK_CARD_ID)?.scrollIntoView({ block: 'start' })
    follow.current = false
  }, [soakFirst])
  const soak: Region[] = hasSoak ? [{ id: 'soak', node: <div id={SOAK_CARD_ID} className="scroll-mt-4">{pending(<BedSoakCard />)}</div>, x: 0 }] : []

  const regions: Region[] = [
    // Nothing on Skew moves the printer, and Filament homes what it needs itself.
    ...(tab === 'skew' || tab === 'filament' ? [] : [{ id: 'homing', node: <HomingStatus />, span: 2 }]),
    ...(savePending ? [{ id: 'save', node: <SaveConfigNotice />, span: 2 }] : []),
    ...(tab === 'full' ? [
      ...(camera ? [{ id: 'camera', node: <TuneCamera card tall />, x: 1 }] : []),
      { id: 'full', node: pending(<FullCalibration phase={phase} chopper={chopper} />), x: 0 },
    ] : tab === 'bed' ? [
      ...(soakFirst ? soak : []),
      ...(hasMesh ? [{ id: 'mesh', node: <div id={MESH_CARD_ID} className="scroll-mt-4">{pending(<MeshCard />)}</div>, x: 0 }] : []),
      ...(camera ? [{ id: 'camera', node: <TuneCamera card />, x: 1 }] : []),
      ...(hasMesh ? [{ id: 'profiles', node: pending(<ProfilesCard />), x: 1 }] : []),
      ...(leveling ? [{ id: 'leveling', node: pending(<LevelingCard />), x: 1 }] : []),
      ...(soakFirst ? [] : soak),
    ] : tab === 'probe' ? [
      ...(camera ? [{ id: 'camera', node: <TuneCamera card tall />, x: 1 }] : []),
      ...(accuracy ? [{ id: 'accuracy', node: pending(<ProbeAccuracyCard />), x: 0 }] : []),
      ...(loadCell ? [{ id: 'load-cell', node: pending(<LoadCellCard />), x: 0 }] : []),
      { id: 'endstops', node: pending(<EndstopsCard />), x: 0 },
    ] : tab === 'motion' ? [{ id: 'motion', node: pending(<MotionPanel phase={phase} chopper={chopper} />), span: 2 }, { id: 'sweep', node: <SettingsRowTarget.Provider value={row}><VoSettingCards groups={VO_SETTING_PAGES.motion} /></SettingsRowTarget.Provider>, span: 2 }]
      : tab === 'filament' ? [{ id: 'filament', node: pending(<FilamentCards />), span: 2 }]
      : [{ id: 'skew', node: pending(<SkewCard />), span: 2 }]),
  ]
  const definition = regionPage({
    route: 'tune',
    title: t('app.nav.tune'),
    actions: <Segmented label={t('app.nav.tune')} value={tab} options={tuneTabs(has).map((value) => ({ value, label: labels[value], href: href('tune', value) }))} />,
    regions: Object.fromEntries(regions.map(({ id, node }) => [id, () => node])),
    grid: layout(regions, wide && camera ? 2 : 1),
    phone: layout(regions, 1),
  })
  return <DashboardPage definition={definition} />
}
