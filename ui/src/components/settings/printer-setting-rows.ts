import { useMemo } from 'react'
import { t, type MessageKey } from '../../i18n'
import { record } from '../../lib/json'
import { useBoxPresent } from '../../state/box'
import { usePrinter } from '../../state/printer'
import { boxFansSlowed, meshGridStatus, VO_SETTINGS, type VoSetting, type VoSettingContext } from '../../state/vo-settings'
import type { SearchEntry } from './search-settings'

const ALIASES: Readonly<Record<string, MessageKey>> = {
  vo_box_runout: 'settings.search.alias.box_runout',
  vo_quiet_hours: 'settings.search.alias.quiet_hours',
  vo_bed_mesh_probe_count: 'settings.search.alias.probe_count',
}

/** The same capability and saved-value checks drive both the rows and their search results. */
export function usePrinterSettingRows() {
  const objects = usePrinter((s) => s.objects)
  const closedLoop = usePrinter((s) => !!s.settings['closed_loop x'])
  const stepLoss = usePrinter((s) => s.status.vo_step_loss_monitor?.available === true)
  const box = useBoxPresent()
  const variables = usePrinter((s) => record(s.status.save_variables?.variables))
  const gridStatus = usePrinter((s) => s.status.vo_bed_mesh_grid)
  const grid = useMemo(() => meshGridStatus(gridStatus), [gridStatus])
  const measuresFilament = usePrinter((s) => s.status.vo_pressure_curve?.supported === true)
  const context: VoSettingContext = { objects, closedLoop, stepLoss, box, meshGrid: !!grid, measuresFilament }
  context.boxFanSlowed = boxFansSlowed(context, variables)
  const shown = VO_SETTINGS.filter((s) => !s.when || s.when(context))
  return { shown, grid, variables }
}

export function printerSettingTitle(setting: VoSetting) {
  return setting.boxTitle
    ? t(`settings.printer.${setting.boxTitle.key}` as MessageKey, { n: setting.boxTitle.n })
    : t(`settings.printer.${setting.name}` as MessageKey)
}

export const printerSettingDescription = (setting: VoSetting) =>
  setting.bare ? undefined : t(`settings.printer.${setting.name}_sub` as MessageKey)

export function printerSearchEntry(setting: VoSetting): SearchEntry {
  const alias = ALIASES[setting.name]
  const group = t(`settings.printer.groups.${setting.group}` as MessageKey)
  return {
    section: 'printer',
    id: setting.name,
    title: printerSettingTitle(setting),
    description: printerSettingDescription(setting),
    aliases: alias ? `${group} ${t(alias)}` : group,
  }
}
