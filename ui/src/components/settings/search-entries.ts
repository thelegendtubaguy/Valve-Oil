import { t } from '../../i18n'
import { useStore } from '../../lib/store'
import { useCamera } from '../../state/camera'
import { useTimelapse } from '../../state/history'
import { ADVANCED_CONTROLS, PICTURE_CONTROLS, shownControls } from '../../state/camera-model'
import { usePrinter } from '../../state/printer'
import { printerClock } from '../../state/printer-clock'
import { LUBRICATE_JOBS, lubricateOffered } from '../../state/lubricate'
import { valveOil } from '../../state/valve-oil'
import type { TimelapseSettings } from '../history/logic'
import type { SearchEntry } from './search-settings'
import {
  CAMERA_ROWS, GENERAL_ROWS, PASSWORD_ROWS, PREVIEW_ROWS, TIMELAPSE_ROWS, TOOLHEAD_ROWS, TOUCHSCREEN_ROWS,
  hasRgbLight, timelapseAvailability, toolheadAvailability, type SettingSearchRow,
} from './search-rows'

const entries = (section: string, rows: readonly SettingSearchRow[]): SearchEntry[] =>
  rows.map(([id, sub]) => ({ section, id, title: t(id), description: sub && t(sub) }))

const { clock, ...general } = GENERAL_ROWS
const { forceMove, bedScrews, ...toolhead } = TOOLHEAD_ROWS
const { rgbSleep, ...touchscreen } = TOUCHSCREEN_ROWS
const {
  enabled, hyperlapseCycle, parkPosition, parkX, parkY, parkZHop, parkSpeed, parkTime, fwRetract,
  retractDistance, retractSpeed, extrudeDistance, extrudeSpeed, targetLength, minFps, maxFps, outputFps, ...timelapse
} = TIMELAPSE_ROWS

function timelapseRows(s: TimelapseSettings | null): SettingSearchRow[] {
  if (!s) return []
  const has = timelapseAvailability(s)
  if (!has.on) return [enabled]
  return [
    enabled,
    ...Object.values(timelapse),
    ...(has.hyperlapse ? [hyperlapseCycle] : []),
    ...(has.park ? [parkPosition, parkZHop, parkSpeed, parkTime, fwRetract] : []),
    ...(has.park && has.customPark ? [parkX, parkY] : []),
    ...(has.park && has.manualRetract ? [retractDistance, retractSpeed, extrudeDistance, extrudeSpeed] : []),
    ...(has.variableFps ? [targetLength, minFps, maxFps] : [outputFps]),
  ]
}

const { zoom, resolution, rate, ...controls } = CAMERA_ROWS

// How often to remind of oiling the rods and greasing the screws is chosen in each job, under Control.
const lubricateEntries = (): SearchEntry[] => LUBRICATE_JOBS.map((job) => ({
  section: `lubricate-${job}`,
  route: ['control', 'lubricate', job],
  title: job === 'rods' ? t('lubricate.rods.title') : t('lubricate.screws.title'),
  description: t('lubricate.reminder'),
  aliases: t('lubricate.tab'),
}))

export function useSearchEntries(): SearchEntry[] {
  const rgb = usePrinter(hasRgbLight)
  const toolheadHas = usePrinter(toolheadAvailability)
  const hasClock = useStore(printerClock, (s) => s != null)
  const hasScreen = useStore(valveOil, (s) => !!s.status?.screen)
  const lubricate = usePrinter(lubricateOffered)
  const camera = useCamera()
  const timelapseSettings = useTimelapse((s) => s.settings)

  return [
    ...entries('general', [...Object.values(general), ...(hasClock ? [clock] : [])]),
    ...entries('toolhead', [
      ...Object.values(toolhead),
      ...(toolheadHas.forceMove ? [forceMove] : []),
      ...(toolheadHas.bedScrews ? [bedScrews] : []),
    ]).map((entry) => ({ ...entry, dialog: 'toolhead' as const })),
    ...entries('gcode-preview', Object.values(PREVIEW_ROWS)).map((entry) => ({ ...entry, dialog: 'preview' as const })),
    ...entries('network', Object.values(PASSWORD_ROWS)),
    ...entries('touchscreen', hasScreen ? [...Object.values(touchscreen), ...(rgb ? [rgbSleep] : [])] : []),
    ...(lubricate ? lubricateEntries() : []),
    ...entries('camera', timelapseRows(timelapseSettings)),
    ...entries('camera', camera ? [zoom, resolution, rate, ...shownControls(camera.controls, [...PICTURE_CONTROLS, ...ADVANCED_CONTROLS]).map((c) => controls[c.id])] : [])
      .map((entry) => ({ ...entry, dialog: 'camera' as const, aliases: t('settings.cameras.picture.title') })),
  ]
}
