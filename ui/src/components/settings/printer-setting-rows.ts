import { useMemo } from 'react'
import { t, type MessageKey } from '../../i18n'
import { optionalText, record } from '../../lib/json'
import { useBoxPresent } from '../../state/box'
import { usePrinter } from '../../state/printer'
import { boxFansSlowed, meshGridStatus, voSettingPage, voSettingValue, VO_SETTINGS, type VoSetting, type VoSettingContext } from '../../state/vo-settings'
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
  const hotendFanStockPin = usePrinter((s) => optionalText(s.status.vo_hotend_fan?.stock_pin))
  const context: VoSettingContext = { objects, closedLoop, stepLoss, box, meshGrid: !!grid, measuresFilament, hotendFanStockPin }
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

/** A setting whose switch is off isn't shown, so its result leads to the switch. */
export function printerSearchEntry(setting: VoSetting, variables: Record<string, unknown>): SearchEntry {
  const needs = setting.needs && !setting.forces ? VO_SETTINGS.find((s) => s.name === setting.needs) : undefined
  const hidden = needs?.kind === 'switch' && voSettingValue(needs, variables, {}) === false
  const id = hidden ? needs.name : setting.name
  const page = voSettingPage(setting.group)
  const alias = ALIASES[setting.name]
  const group = t(`settings.printer.groups.${setting.group}` as MessageKey)
  return {
    section: page,
    id,
    route: page === 'motion' ? ['tune', 'motion', id] : page === 'diagnostics' ? ['system', 'diagnostics', id] : undefined,
    title: printerSettingTitle(setting),
    description: printerSettingDescription(setting),
    aliases: alias ? `${group} ${t(alias)}` : group,
  }
}
