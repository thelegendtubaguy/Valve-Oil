import { useState, type ReactNode } from 'react'
import { ChevronDown, Ellipsis, Fan, Flame, Snowflake, Thermometer } from 'lucide-react'
import { Card, Dialog, DialogActions, Field, MenuButton, KV, confirm } from '../ui'
import { TempChart } from '../TempChart'
import { Note, RowsCard, pickObjects, send } from './common'
import { prettyName } from '../../lib/format'
import { isActive, useJobActive, usePrinting } from '../../state/job'
import { TargetStepper, startTarget } from './TargetStepper'
import { advertisedMax, boxHeaterNumber, calibrateGcode, PID_STOP_METHOD, heaterGcode, heaterLabel, targetError, targetRange, type HeaterConfig } from './heaters'
import { MpcBadge } from './MpcBadge'
import { encodeGcodeParamValue, gcode } from './gcode'
import { attempt } from '../toast'
import { client, printer, useHasCommand, useKlippyReady, useObject, usePrinter } from '../../state/printer'
import { applyPreset, usePresets } from '../../state/presets'
import { boxHeaterMax } from '../../state/box'
import { useBoxSelect } from '../box/use-box-select'
import { navigate } from '../../lib/router'
import { t } from '../../i18n'
import { tr } from '../../i18n/rich'

/** The targets a heater takes now. A Box heater stays within the lowest limit among the filaments loaded in its Box. */
export function useHeaterRange(obj: string, target: number) {
  const cfg = usePrinter((s) => s.settings[obj.toLowerCase()] as HeaterConfig | undefined)
  const advertised = usePrinter((s) => advertisedMax(s.settings, obj))
  const n = boxHeaterNumber(obj)
  const limit = useBoxSelect(n != null ? (box) => boxHeaterMax(box, n, Infinity) : null) ?? Infinity
  return targetRange(cfg, Number.isFinite(limit) ? limit : advertised, target)
}

const heaterName = (obj: string) => heaterLabel(obj, (n) => t('box.heater.dialog_title', { n }))

/** Temperature history, independent of heater controls. */
export function TemperatureChartCard() {
  return <TempChart className="min-h-[300px]" />
}

/** Turns heaters off from either temperature surface; print-end macros own active chamber ventilation. */
async function coolDown() {
  const active = isActive(printer.get().status.print_stats?.state)
  if (active && !(await confirm({ title: t('control.temps.cool_down_title'), body: t('control.temps.cool_down_body'), confirm: t('control.temps.cool_down'), danger: true }))) return
  send('TURN_OFF_HEATERS')
}

/** Presets and Cool down, beside the temperatures. Home hides Presets while filament dries on the bed, and puts its Dry button between. */
export function TempsActions({ presets: showPresets = true, children }: { presets?: boolean; children?: ReactNode }) {
  const [presets] = usePresets()
  const ready = useKlippyReady()
  return (
    <>
      {!showPresets ? null : presets.length ? (
        <MenuButton
          className="btn btn-sm in-[.card]:px-2! in-[.card]:py-0.5! in-[.card]:text-[11.5px] max-sm:px-2! max-sm:text-[11.5px]"
          label={t('control.temps.presets')}
          button={
            <>
              {t('control.temps.presets')} <ChevronDown size={12} />
            </>
          }
          items={presets.map((p) => ({ label: p.name, onSelect: () => void attempt(() => applyPreset(p)), disabled: !ready }))}
        />
      ) : (
        <button type="button" className="btn btn-sm in-[.card]:px-2! in-[.card]:py-0.5! in-[.card]:text-[11.5px] max-sm:px-2! max-sm:text-[11.5px]" aria-label={`${t('control.temps.presets')}: ${t('control.temps.no_presets')}`} onClick={() => navigate('settings', 'filament')}>
          {t('control.temps.presets')}
        </button>
      )}
      {children}
      <button
        type="button"
        className="btn btn-sm in-[.card]:px-2! in-[.card]:py-0.5! in-[.card]:text-[11.5px] max-sm:px-2! max-sm:text-[11.5px]"
        disabled={!ready}
        onClick={coolDown}
      >
        <Snowflake size={12} /> {t('control.temps.cool_down')}
      </button>
    </>
  )
}

export function HeatersCard() {
  const heaters = usePrinter((s) => pickObjects(s.objects, 'heaters', (objects) => objects.filter((o) => o === 'extruder' || o === 'heater_bed' || o.startsWith('heater_generic '))))
  const plain = heaters.filter((o) => boxHeaterNumber(o) == null)
  const box = heaters.filter((o) => boxHeaterNumber(o) != null)
  return (
    <Card className="@container" title={t('control.temps.heaters')} icon={<Flame size={14} />}>
      <div className="grid gap-1">
        {[...plain, ...box].map((o) => (
          <HeaterRow key={o} obj={o} />
        ))}
      </div>
      <Note>{t('control.temps.heaters_note')}</Note>
    </Card>
  )
}

function HeaterRow({ obj }: { obj: string }) {
  const st = usePrinter((s) => s.status[obj] ?? {})
  const printing = usePrinting()
  const ready = useKlippyReady()
  const mpc = useHasCommand('MPC_CALIBRATE')
  const [calibrate, setCalibrate] = useState<'pid' | 'mpc' | null>(null)
  const target = (st.target as number | undefined) ?? 0
  const temp = st.temperature as number | undefined
  const power = (st.power as number | undefined) ?? 0
  const range = useHeaterRange(obj, target)
  const label = heaterName(obj)
  const pid = useObject('pid_calibrate')
  const calibrating = ready && pid.heater === obj
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1.5 rounded-lg px-1 py-1.5 @[25rem]:grid-cols-[minmax(0,1fr)_minmax(150px,190px)_auto]">
      <div className="min-w-0">
        <div className="flex items-baseline gap-2">
          <span className="min-w-0 truncate font-semibold">{label}</span>
          <MpcBadge obj={obj} />
          <span className={`num ml-auto text-[17px] font-bold ${target > 0 ? 'text-accent-ink' : ''}`}>
            {temp != null ? temp.toFixed(1) : '—'}
            <span className="text-[12px] text-ink-3">°C</span>
          </span>
        </div>
        <div className="mt-1 flex items-center gap-2">
          <span className="h-1 flex-1 overflow-hidden rounded-full bg-inset" title={t('control.temps.heater_power')}>
            <i className="block h-full rounded-full transition-[width] duration-500" style={{ width: `${Math.round(power * 100)}%`, background: 'var(--orange)' }} />
          </span>
          <span className="num w-9 text-right text-[11.5px] text-ink-3" title={t('control.temps.heater_power')}>{target > 0 ? `${Math.round(power * 100)}%` : ''}</span>
        </div>
      </div>
      <div className="col-span-2 row-start-2 @[25rem]:col-span-1 @[25rem]:col-start-2 @[25rem]:row-start-1">
        {calibrating ? (
          <PidProgress progress={Number(pid.progress) || 0} />
        ) : (
          <TargetStepper label={label} start={startTarget(obj)} target={target} range={range} disabled={!ready} onSet={(v) => send(heaterGcode(obj, v))} />
        )}
      </div>
      <div className="col-start-2 row-start-1 @[25rem]:col-start-3">
        <MenuButton
          label={t('control.temps.actions', { name: label })}
          button={<Ellipsis size={16} />}
          items={[
            { label: t('box.heater.turn_off'), onSelect: () => send(heaterGcode(obj, 0)), disabled: printing || !ready || target === 0 },
            mpc && obj === 'extruder' && { label: <span className="code">MPC_CALIBRATE</span>, onSelect: () => setCalibrate('mpc'), disabled: printing || !ready }, // i18n-ignore: command names
            { label: <span className="code">PID_CALIBRATE</span>, onSelect: () => setCalibrate('pid'), disabled: printing || !ready }, // i18n-ignore: command names
          ]}
        />
      </div>
      {range.locked && <div className="col-span-2 text-[12px] text-ink-3 @[25rem]:col-span-3">{t('control.temps.box_locked')}</div>}
      {calibrate && <CalibrateDialog obj={obj} kind={calibrate} onClose={() => setCalibrate(null)} />}
    </div>
  )
}

/** A PID calibration's progress and Stop, in place of the heater's target, which the calibration sets itself. */
function PidProgress({ progress }: { progress: number }) {
  const [stopping, setStopping] = useState(false)
  const stop = () => {
    setStopping(true)
    void attempt(() => client.call(PID_STOP_METHOD))
  }
  return (
    <div className="flex items-center gap-2">
      <div className="bar h-1.5! min-w-0 flex-1" role="progressbar" aria-label={t('control.temps.calibrating')} aria-valuenow={Math.round(progress * 100)} aria-valuemin={0} aria-valuemax={100}>
        <i style={{ width: `${Math.round(progress * 100)}%` }} />
      </div>
      <button type="button" className="btn btn-danger" disabled={stopping} onClick={stop}>{t('common.stop')}</button>
    </div>
  )
}

function CalibrateDialog({ obj, kind, onClose }: { obj: string; kind: 'pid' | 'mpc'; onClose: () => void }) {
  const cfg = usePrinter((s) => s.settings[obj.toLowerCase()] as HeaterConfig | undefined)
  const advertised = usePrinter((s) => advertisedMax(s.settings, obj))
  const printing = useJobActive()
  const ready = useKlippyReady()
  // The save writes every pending value, so one from elsewhere is the operator's to keep or discard first.
  const pending = !!useObject('configfile').save_config_pending
  const [target, setTarget] = useState(String(startTarget(obj)))
  const [breakpoints, setBreakpoints] = useState('')
  const range = targetRange(cfg, advertised)
  const value = Number(target)
  const error = target.trim() === '' || !(value > 0) ? t('control.temps.target_positive') : targetError(value, range)
  const bp = breakpoints.trim() === '' ? null : Number(breakpoints)
  const bpError = bp != null && !(Number.isInteger(bp) && bp >= 2 && bp <= 11) ? t('control.temps.breakpoints_error') : null
  const name = heaterName(obj)
  const command = kind === 'pid' ? 'PID_CALIBRATE' : 'MPC_CALIBRATE'
  const run = () => {
    if (error || bpError || !ready || pending || isActive(printer.get().status.print_stats?.state)) return
    send(calibrateGcode(command, obj, value, kind === 'mpc' ? bp : null))
    onClose()
  }
  return (
    <Dialog
      open
      onClose={onClose}
      title={t('control.temps.calibrate_title', { kind: kind === 'pid' ? 'PID' : 'MPC', name })}
      footer={<DialogActions onCancel={onClose} onConfirm={run} disabled={!!error || !!bpError || printing || pending || !ready} label={t('control.temps.calibrate')} />}
    >
      <div className="grid gap-3">
        <Field label={t('control.temps.target_temperature')}>
          <input className="field" inputMode="numeric" autoFocus value={target} onChange={(e) => setTarget(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && run()} />
          {error && <span className="text-[12px] text-bad">{error}</span>}
        </Field>
        {kind === 'mpc' && (
          <Field label={t('control.temps.fan_breakpoints')}>
            <input className="field" inputMode="numeric" value={breakpoints} onChange={(e) => setBreakpoints(e.target.value)} />
            {bpError && <span className="text-[12px] text-bad">{bpError}</span>}
          </Field>
        )}
        <div className="text-[12.5px] text-ink-2">
          {tr('control.temps.calibrate_note', { command: <span className="code">{command}</span>, name: name.toLowerCase() })}
        </div>
        {printing && <Note tone="warn">{t('control.temps.calibrate_locked')}</Note>}
        {!printing && pending && <Note tone="warn">{t('tune.full.block_pending')}</Note>}
      </div>
    </Dialog>
  )
}

export function TemperatureFansCard() {
  const fans = usePrinter((s) => pickObjects(s.objects, 'temperature fans', (objects) => objects.filter((o) => o.startsWith('temperature_fan ') && !o.slice(16).startsWith('_'))))
  return <RowsCard className="@container" title={t('control.temps.temperature_fans')} icon={<Fan size={14} />} objs={fans} row={TemperatureFanRow} rows="gap-1" />
}

export function TemperatureFanRow({ obj }: { obj: string }) {
  const st = usePrinter((s) => s.status[obj] ?? {})
  const cfg = usePrinter((s) => s.settings[obj.toLowerCase()] as HeaterConfig | undefined)
  const target = (st.target as number | undefined) ?? 0
  const label = prettyName(obj)
  const ready = useKlippyReady()
  return (
    <div className="grid grid-cols-1 items-center gap-x-3 gap-y-1.5 py-1.5 @[24rem]:grid-cols-[minmax(0,1fr)_minmax(150px,190px)]">
      <div className="min-w-0">
        <div className="truncate font-semibold">{label}</div>
        <div className="num text-[12.5px] text-ink-3">
          {t('control.temps.fan_speed', { temp: typeof st.temperature === 'number' ? `${st.temperature.toFixed(1)} °C` : '—', speed: Math.round(((st.speed as number | undefined) ?? 0) * 100) })}
        </div>
      </div>
      <TargetStepper label={label} target={target} range={targetRange(cfg, null, target)} disabled={!ready} onSet={(v) => send(gcode`SET_TEMPERATURE_FAN_TARGET TEMPERATURE_FAN=${encodeGcodeParamValue(obj.slice(16))} TARGET=${v}`)} />
    </div>
  )
}

export function SensorsCard() {
  const sensors = usePrinter((s) => pickObjects(s.objects, 'sensors', (objects) => objects.filter((o) => (o.startsWith('temperature_sensor ') || o.startsWith('temperature_probe ')) && !o.split(' ')[1].startsWith('_'))))
  return <RowsCard title={t('control.temps.sensors')} icon={<Thermometer size={14} />} objs={sensors} row={SensorRow} rows="" empty={t('control.temps.no_sensors')} />
}

function SensorRow({ obj }: { obj: string }) {
  const st = usePrinter((s) => s.status[obj] ?? {})
  const temp = st.temperature as number | undefined
  const lo = st.measured_min_temp as number | undefined
  const hi = st.measured_max_temp as number | undefined
  return (
    <KV k={prettyName(obj)}>
      {temp != null ? `${temp.toFixed(1)} °C` : '—'}
      {lo != null && hi != null && <span className="ml-2 text-[11.5px] font-medium text-ink-3">{`${lo.toFixed(0)}–${hi.toFixed(0)}`}</span>}
    </KV>
  )
}
