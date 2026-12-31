import { t } from '../../i18n'
import { useStore } from '../../lib/store'
import { useTimelapse } from '../../state/history'
import { usePrinter } from '../../state/printer'
import { printerClock } from '../../state/printer-clock'
import { valveOil } from '../../state/valve-oil'
import type { TimelapseSettings } from '../history/logic'
import type { SearchEntry } from './search-settings'
import {
  FILES_ROWS, GENERAL_ROWS, PASSWORD_ROWS, PREVIEW_ROWS, TIMELAPSE_ROWS, TOOLHEAD_ROWS, TOUCHSCREEN_ROWS,
  hasRgbLight, hasTrinamicDrivers, timelapseAvailability, toolheadAvailability, type SettingSearchRow,
} from './search-rows'

const entries = (section: string, rows: readonly SettingSearchRow[]): SearchEntry[] =>
  rows.map(([id, sub]) => ({ section, id, title: t(id), description: sub && t(sub) }))

const { clock, warnDrivers, ...general } = GENERAL_ROWS
const { forceMove, bedScrews, screwsTilt, ...toolhead } = TOOLHEAD_ROWS
const { rgbSleep, ...touchscreen } = TOUCHSCREEN_ROWS
const {
  hyperlapseCycle, parkPosition, parkX, parkY, parkZHop, parkSpeed, parkTime, fwRetract,
  retractDistance, retractSpeed, extrudeDistance, extrudeSpeed, targetLength, minFps, maxFps, outputFps, ...timelapse
} = TIMELAPSE_ROWS

function timelapseRows(s: TimelapseSettings | null): SettingSearchRow[] {
  if (!s) return []
  const has = timelapseAvailability(s)
  return [
    ...Object.values(timelapse),
    ...(has.hyperlapse ? [hyperlapseCycle] : []),
    ...(has.park ? [parkPosition, parkZHop, parkSpeed, parkTime, fwRetract] : []),
    ...(has.park && has.customPark ? [parkX, parkY] : []),
    ...(has.park && has.manualRetract ? [retractDistance, retractSpeed, extrudeDistance, extrudeSpeed] : []),
    ...(has.variableFps ? [targetLength, minFps, maxFps] : [outputFps]),
  ]
}

export function useSearchEntries(): SearchEntry[] {
  const trinamic = usePrinter(hasTrinamicDrivers)
  const rgb = usePrinter(hasRgbLight)
  const toolheadHas = usePrinter(toolheadAvailability)
  const hasClock = useStore(printerClock, (s) => s != null)
  const hasScreen = useStore(valveOil, (s) => !!s.status?.screen)
  const timelapseSettings = useTimelapse((s) => s.settings)

  return [
    ...entries('general', [...Object.values(general), ...(hasClock ? [clock] : []), ...(trinamic ? [warnDrivers] : [])]),
    ...entries('toolhead', [
      ...Object.values(toolhead),
      ...(toolheadHas.forceMove ? [forceMove] : []),
      ...(toolheadHas.bedScrews ? [bedScrews] : []),
      ...(toolheadHas.screwsTilt ? [screwsTilt] : []),
    ]),
    ...entries('files', Object.values(FILES_ROWS)),
    ...entries('gcode-preview', Object.values(PREVIEW_ROWS)),
    ...entries('password', Object.values(PASSWORD_ROWS)),
    ...entries('touchscreen', hasScreen ? [...Object.values(touchscreen), ...(rgb ? [rgbSleep] : [])] : []),
    ...entries('timelapse', timelapseRows(timelapseSettings)),
  ]
}
