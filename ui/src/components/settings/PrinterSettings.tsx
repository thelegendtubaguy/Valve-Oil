import { useContext, useMemo, useState, type ReactNode } from 'react'
import { Activity, Bell, CircleHelp, Disc3, Droplets, Fan, Gauge, Hourglass, Moon, Play, Printer, RotateCcw, ShieldCheck, Wrench } from 'lucide-react'
import { Stepper, Toggle } from '../ui'
import { gcode } from '../control/gcode'
import { usePrinter, useKlippyReady } from '../../state/printer'
import { VO_SETTINGS, meshGridCommand, meshGridRange, meshGridValues, voDocUrl, voSettingSave, voSettingValue, voWindowCommand, voWindowValid, voWindowValue, type MeshGridStatus, type Pair, type VoChoice, type VoHourWindow, type VoMeshGrid, type VoSettingGroup, type VoValueSetting } from '../../state/vo-settings'
import { FoldedCard, HourSelect, Row, SettingsCard, SettingsRowTarget, settingAnchor } from './common'
import { t, type MessageKey } from '../../i18n'
import { HotendButton } from '../tune/HotendChoice'
import { useMeasuredHere } from '../tune/use-measured'
import { Slider, send } from '../control/common'
import { fmtHour } from '../../lib/format'
import { printerSettingDescription, printerSettingTitle, usePrinterSettingRows } from './printer-setting-rows'

// Valve Oil's saved settings, the ones docs/settings.md lists, grouped as cards. Each is saved on the printer with
// SAVE_VARIABLE and takes effect at once unless it says otherwise. A printer without the hardware a setting is for
// doesn't show it.

// The status fields settings show as the value in use; the page follows only these, not every status update.
const IN_USE = VO_SETTINGS.flatMap((s) => (s.inUse ? [s.inUse] : []))

const GROUP_ICONS: Record<VoSettingGroup, ReactNode> = {
  print: <Play size={14} />,
  idle: <Hourglass size={14} />,
  filament: <Disc3 size={14} />,
  humidity: <Droplets size={14} />,
  box_advanced: <Wrench size={14} />,
  parts: <Printer size={14} />,
  motion: <ShieldCheck size={14} />,
  fans: <Fan size={14} />,
  hardware_advanced: <Wrench size={14} />,
  alerts: <Bell size={14} />,
  quiet: <Moon size={14} />,
  calibration: <Gauge size={14} />,
  diagnostics: <Activity size={14} />,
}

/** The cards of `groups`, each with the settings of its group this printer has, or no card without one. A setting that
 * does nothing while another switch is off shows once that switch is on. */
export function VoSettingCards({ groups }: { groups: readonly VoSettingGroup[] }) {
  const { shown, grid, variables } = usePrinterSettingRows()
  const inUseValues = usePrinter((s) => IN_USE.map(([object, field]) => s.status[object]?.[field]))
  const status = useMemo(() => {
    const out: Record<string, Record<string, unknown>> = {}
    IN_USE.forEach(([object, field], i) => ((out[object] ??= {})[field] = inUseValues[i]))
    return out
  }, [inUseValues])
  const ready = useKlippyReady()
  const { known } = useMeasuredHere()
  const target = useContext(SettingsRowTarget)
  const value = (name: string) => {
    const setting = VO_SETTINGS.find((s) => s.name === name)
    return setting && setting.kind !== 'grid' && setting.kind !== 'window' ? voSettingValue(setting, variables, status) : undefined
  }
  // A switch another one forces on while that is on, as the module keeps it on.
  const forced = (name: string) => shown.some((s) => s.needs === name && s.forces && value(s.name) === true)

  return (
    <>
      {groups.map((group) => {
        const rows = shown.filter((s) => s.group === group && (!s.needs || s.forces || value(s.needs) !== false))
        const hotend = group === 'parts' && known
        if (!rows.length && !hotend) return null
        const title = t(`settings.printer.groups.${group}` as MessageKey)
        const body = (
          <>
            {hotend && (
              <Row title={<SettingTitle name={t('tune.hotend.title')} doc="tools.md#hotends" />} wide>
                <HotendButton className="w-full" />
              </Row>
            )}
            {rows.map((s) =>
              s.kind === 'grid' ? (
                grid && <MeshGridRow key={s.name} setting={s} status={grid} variables={variables} disabled={!ready} />
              ) : s.kind === 'window' ? (
                <WindowRow key={s.name} setting={s} variables={variables} disabled={!ready} />
              ) : (
                <SettingRow key={s.name} setting={s} value={forced(s.name) || voSettingValue(s, variables, status)} disabled={!ready} locked={forced(s.name)} />
              ),
            )}
          </>
        )
        return group.endsWith('_advanced') ? (
          // A search result inside opens it.
          <FoldedCard key={`${group}-${target ?? ''}`} title={title} icon={GROUP_ICONS[group]} open={rows.some((s) => s.name === target)} about={rows.map(printerSettingTitle).join(', ')}>
            {body}
          </FoldedCard>
        ) : (
          <SettingsCard key={group} title={title} icon={GROUP_ICONS[group]}>
            {body}
          </SettingsCard>
        )
      })}
    </>
  )
}

function SettingTitle({ name, doc }: { name: string; doc: string }) {
  return (
    <>
      {name}
      {/* The space doesn't break, so the ? stays with the name's last word. */}
      {'\u00a0'}
      <a className="relative inline-flex align-[-2px] text-ink-3 hover:text-accent-ink pointer-coarse:after:absolute pointer-coarse:after:-inset-2.5" href={voDocUrl(doc)} target="_blank" rel="noreferrer" aria-label={t('settings.printer.more_named', { name })} title={t('settings.printer.more')}>
        <CircleHelp size={13} />
      </a>
    </>
  )
}

/** A button that reads as a link in a setting's text, putting printer.cfg's value back. */
function ResetButton({ value, disabled, onClick }: { value: string; disabled: boolean; onClick: () => void }) {
  return (
    <button type="button" className="inline-flex items-center gap-1 border-0 bg-transparent p-0 align-baseline font-medium text-accent-ink hover:underline" disabled={disabled} onClick={onClick}>
      <RotateCcw size={11} /> {t('settings.printer.reset', { value })}
    </button>
  )
}

function SettingRow({ setting, value, disabled, locked }: { setting: VoValueSetting; value: boolean | number | string; disabled: boolean; locked: boolean }) {
  const name = printerSettingTitle(setting)
  const save = (v: boolean | number | string) => send(voSettingSave(setting, v))
  const title = <SettingTitle name={name} doc={setting.doc} />
  const sub = (!setting.bare || setting.restart) && (
    <>
      {!setting.bare && <>{printerSettingDescription(setting)} </>}
      {setting.restart && t('settings.printer.restart')}
    </>
  )
  if (setting.kind === 'switch')
    return (
      <Row id={settingAnchor(setting.name)} title={title} sub={sub} beside>
        <Toggle checked={value as boolean} disabled={disabled || locked} label={name} onChange={save} />
      </Row>
    )
  return (
    <Row id={settingAnchor(setting.name)} title={title} sub={sub} wide>
      {setting.kind === 'number' && setting.slider ? (
        <Slider label={name} value={value as number} onCommit={save} min={setting.min} max={setting.max} step={setting.step} format={(v) => `${v}${setting.unit}`} disabled={disabled} />
      ) : setting.kind === 'number' ? (
        <Stepper label={name} value={value as number} onChange={save} step={setting.step} min={setting.min} max={setting.max} digits={setting.digits} unit={unitLabel(setting.unit)} disabled={disabled} />
      ) : setting.kind === 'choice' ? (
        <Choice setting={setting} value={value as string} disabled={disabled} onChange={save} label={name} />
      ) : (
        <MeshProfile value={value as string} disabled={disabled} onChange={save} label={name} />
      )}
    </Row>
  )
}

/**
 * An X and a Y of the bed mesh, each a stepper within what vo_bed_mesh_grid takes given the others, saved as a pair.
 * Reset goes back to printer.cfg's value, which the mesh uses while nothing is saved.
 */
function MeshGridRow({ setting, status, variables, disabled }: { setting: VoMeshGrid; status: MeshGridStatus; variables: Record<string, unknown>; disabled: boolean }) {
  const name = printerSettingTitle(setting)
  const values = meshGridValues(variables, status)
  const value = values[setting.option]
  const configured = status[setting.option]
  const count = setting.option === 'probe_count'
  const save = (v: Pair | null) => send(meshGridCommand(setting.option, v))
  const changed = value[0] !== configured[0] || value[1] !== configured[1]
  const shown = count ? `${configured[0]} × ${configured[1]}` : `${configured[0]}, ${configured[1]} mm`
  const sub = (
    <>
      {t('settings.printer.restart')} {changed && <ResetButton value={shown} disabled={disabled} onClick={() => save(null)} />}
    </>
  )
  return (
    <Row id={settingAnchor(setting.name)} title={<SettingTitle name={name} doc={setting.doc} />} sub={sub} wide>
      <div className="grid gap-1.5">
        {([0, 1] as const).map((axis) => {
          const [min, max] = meshGridRange(setting.option, axis, values, status)
          const label = `${name} ${axis ? 'Y' : 'X'}`
          return (
            <div key={axis} className="flex items-center gap-2">
              <span className="w-3 flex-none text-[12px] font-semibold text-ink-3">{axis ? 'Y' : 'X'}</span>
              <div className="min-w-0 flex-1">
                <Stepper label={label} value={value[axis]} step={count ? 1 : 5} min={min} max={max} digits={0} unit={count ? undefined : 'mm'} disabled={disabled} onChange={(v) => save(axis ? [value[0], Math.round(v)] : [Math.round(v), value[1]])} />
              </div>
            </div>
          )
        })}
      </div>
    </Row>
  )
}

/** A start and an end hour, saved together. Equal hours make no window, so they're kept here, unsaved, until one
 * changes. */
function WindowRow({ setting, variables, disabled }: { setting: VoHourWindow; variables: Record<string, unknown>; disabled: boolean }) {
  const name = printerSettingTitle(setting)
  const [draft, setDraft] = useState<Pair | null>(null)
  const [start, end] = draft ?? voWindowValue(setting, variables)
  const change = (hours: Pair) => {
    const valid = voWindowValid(hours)
    setDraft(valid ? null : hours)
    if (valid) send(voWindowCommand(setting, hours))
  }
  return (
    <Row id={settingAnchor(setting.name)} title={<SettingTitle name={name} doc={setting.doc} />} wide>
      <div className="flex flex-wrap items-center justify-end gap-2">
        <HourSelect value={start} label={t('updates.window.start_hour')} disabled={disabled} format={fmtHour} onChange={(hour) => change([hour, end])} />
        <span className="text-ink-2">{t('updates.window.to')}</span>
        <HourSelect value={end} label={t('updates.window.end_hour')} disabled={disabled} format={fmtHour} onChange={(hour) => change([start, hour])} />
      </div>
      {!voWindowValid([start, end]) && <div className="mt-1 text-right text-[12px] text-bad">{t('settings.printer.window_invalid')}</div>}
    </Row>
  )
}

function Choice({ setting, value, disabled, onChange, label }: { setting: VoChoice; value: string; disabled: boolean; onChange: (v: string) => void; label: string }) {
  const test = setting.test
  const names = usePrinter((s) => s.status.vo_load_alert?.tune_names)
  const options = test === 'VO_LOAD_ALERT_TEST' && Array.isArray(names)
    ? [...names.filter((n): n is string => typeof n === 'string'), 'off', ...setting.options.filter((n) => n === 'default_beep')]
    : setting.options
  return (
    <div className="flex gap-2">
      <select className="field min-w-0 flex-1" aria-label={label} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
        {options.map((option) => (
          <option key={option} value={option}>
            {choiceLabel(setting, option)}
          </option>
        ))}
      </select>
      {test && (
        <button type="button" className="btn btn-sm" disabled={disabled || value === 'off'} onClick={() => send(gcode`${test} TUNE=${value}`)}>
          <Play size={13} /> {t('settings.printer.play')}
        </button>
      )}
    </div>
  )
}

const choiceLabel = (setting: VoChoice, option: string) => {
  if (option === 'default_beep') return t('settings.printer.vo_print_finish_tune_default_beep')
  if (setting.test === 'VO_LOAD_ALERT_TEST') {
    return ['fanfare', 'chime', 'cuckoo', 'arcade', 'robot', 'waltz', 'off'].includes(option)
      ? t(`settings.printer.vo_load_alert_tune_${option}` as MessageKey)
      : option
  }
  return t(`settings.printer.${setting.name}_${option}` as MessageKey)
}

function MeshProfile({ value, disabled, onChange, label }: { value: string; disabled: boolean; onChange: (v: string) => void; label: string }) {
  const profiles = usePrinter((s) => Object.keys(s.status.bed_mesh?.profiles ?? {}))
  const names = value && !profiles.includes(value) ? [...profiles, value] : profiles
  return (
    <select className="field" aria-label={label} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
      <option value="">{t('settings.printer.mesh_fresh')}</option>
      {names.map((name) => (
        <option key={name} value={name}>
          {profiles.includes(name) ? t('settings.printer.mesh_load', { name }) : t('settings.printer.mesh_missing', { name })}
        </option>
      ))}
    </select>
  )
}

/** Seconds and hours are words in some languages; °C and % stay as they are. */
const unitLabel = (unit: string) => (unit === 's' ? t('settings.printer.unit_s') : unit === 'h' ? t('common.hours_unit') : unit)
