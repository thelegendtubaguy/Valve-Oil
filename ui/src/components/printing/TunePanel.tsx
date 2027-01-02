import { useState, type ReactNode } from 'react'
import { ArrowDownToLine, Droplet, Fan, Gauge, Info, Moon, Spline } from 'lucide-react'
import { Choices, Dialog, Notice, Stepper } from '../ui'
import { send, useHomedAxes, usePercent, useZOffset } from '../control/common'
import { fanLabel } from '../control/Outputs'
import { useKlippyReady, usePrinter } from '../../state/printer'
import { gcode, zAdjustGcode } from '../control/gcode'
import { FlowLimit, PressureCurve, usePressureCurve } from '../control/PressureCurve'
import { t, type MessageKey } from '../../i18n'

// The in-print Tune panel, as the touchscreen's Tune screen: speed, flow, pressure advance (where Klipper reports it),
// and Z offset, then the part, aux, and exhaust fans, each as − value +. Heater targets are on Home's Temperatures card.
// Quiet hours slow the moves themselves and leave M220 alone, so the speed tile still shows the operator's own factor.

const Z_STEPS = [0.001, 0.005, 0.01, 0.05]

// QIDI's fans and the M106 P index the printer's own fan macro takes for each; P2 drives both auxiliary fans. Labels
// are message keys, looked up while rendering.
const QIDI_FANS: { obj: string; labelKey: MessageKey | null; p: number }[] = [
  { obj: 'fan_generic cooling_fan', labelKey: 'control.outputs.fan_names.part_fan', p: 0 },
  { obj: 'fan_generic auxiliary_cooling_fan', labelKey: 'home.tune.aux_fan', p: 2 },
  { obj: 'fan_generic chamber_circulation_fan', labelKey: 'home.tune.exhaust_fan', p: 3 },
]

// Kept, so the fan list compares equal from one update to the next on printers without QIDI's fans.
const PART_FAN_ONLY = [{ obj: 'fan', labelKey: null, p: -1 }]
const NO_FANS: typeof PART_FAN_ONLY = []

export function TuneDialog({ onClose }: { onClose: () => void }) {
  const [zStep, setZStep] = useState(Z_STEPS[1])
  const ready = useKlippyReady()
  // The value isn't used while the filament's own curve is.
  const curve = usePressureCurve()
  const hasPa = usePrinter((s) => typeof s.status.extruder?.pressure_advance === 'number') && curve == null
  const fans = usePrinter((s) => {
    const qidi = QIDI_FANS.filter((f) => s.objects.includes(f.obj))
    return qidi.length ? qidi : s.objects.includes('fan') ? PART_FAN_ONLY : NO_FANS
  })
  const quietSpeed = usePrinter((s) => (s.status.vo_quiet_hours?.slowing === true ? Number(s.status.vo_quiet_hours.speed) : null))
  const readingSlowed = usePrinter((s) => s.status.vo_klipper_health?.print_slowing === true)
  return (
    <Dialog open onClose={onClose} title={t('home.tune.title')} size="wide">
      <div className="grid gap-3 @container">
        {quietSpeed != null && Number.isFinite(quietSpeed) && (
          <Notice tone="info" icon={<Moon size={15} />}>
            {t('home.tune.quiet_hours', { speed: quietSpeed })}
          </Notice>
        )}
        {readingSlowed && (
          <Notice tone="info" icon={<Info size={15} />}>
            {t('home.tune.reading_slowed')}
          </Notice>
        )}
        <div className={`grid gap-2.5 ${hasPa ? 'sm:grid-cols-2 lg:grid-cols-4' : 'sm:grid-cols-3'}`}>
          <PercentTile factor="speed_factor" icon={<Gauge size={14} />} label={t('common.speed')} command="M220" step={5} min={10} max={500} />
          <PercentTile factor="extrude_factor" icon={<Droplet size={14} />} label={t('home.tune.flow')} command="M221" step={1} min={50} max={200} />
          {hasPa && <PressureAdvanceTile />}
          <ZOffsetTile step={zStep} />
        </div>
        <FlowLimit />
        {curve != null && <PressureCurve name={curve} disabled={!ready} />}
        {fans.length > 0 && (
          <div className="grid gap-2.5 sm:grid-cols-3">
            {fans.map((f) => (
              <FanTile key={f.obj} obj={f.obj} label={f.labelKey ? t(f.labelKey) : fanLabel('fan')} p={f.p} />
            ))}
          </div>
        )}
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-line pt-3">
          <span className="flex flex-wrap items-center gap-2">
            <span className="text-ink-2">{t('home.tune.z_step')}</span>
            <Choices value={zStep} options={Z_STEPS.map((v) => ({ value: v, label: String(v) }))} onChange={setZStep} />
          </span>
        </div>
      </div>
    </Dialog>
  )
}

function Tile({ icon, label, children }: { icon: ReactNode; label: string; children: ReactNode }) {
  return (
    // A row on a phone, so the whole panel fits on one screen; a tile with the label on top from sm up, and on a phone
    // too narrow for the label and the stepper side by side.
    <div className="tile grid-cols-1 items-center gap-x-2! gap-y-2! py-2.5! max-sm:@min-[300px]:grid-cols-[88px_minmax(0,1fr)]">
      <div className="flex flex-wrap items-center gap-x-1.5 text-[12.5px] font-semibold text-ink-2">
        <span className="text-accent-ink">{icon}</span>
        {label}
      </div>
      {children}
    </div>
  )
}

function PercentTile({ factor, icon, label, command, step, min, max }: { factor: 'speed_factor' | 'extrude_factor'; icon: ReactNode; label: string; command: string; step: number; min: number; max: number }) {
  const ready = useKlippyReady()
  const v = usePercent(factor)
  return (
    <Tile icon={icon} label={label}>
      <Stepper disabled={!ready} label={label} value={v} step={step} min={min} max={max} unit="%" onChange={(x) => send(gcode`${command} S${Math.round(x)}`)} />
    </Tile>
  )
}

function ZOffsetTile({ step }: { step: number }) {
  const ready = useKlippyReady()
  const z = useZOffset()
  const zHomed = useHomedAxes().includes('z')
  // Each click moves the offset by one step from where the clicks started, though Klipper may not have reported the last.
  const set = (v: number, from = z) => send(zAdjustGcode(Math.round((v - from) * 1000) / 1000, zHomed))
  return (
    <Tile icon={<ArrowDownToLine size={14} />} label={t('home.tune.z_offset')}>
      <Stepper disabled={!ready} label={t('home.tune.z_offset')} value={z} step={step} min={-5} max={5} digits={3} relative onChange={set} />
    </Tile>
  )
}

function PressureAdvanceTile() {
  const ready = useKlippyReady()
  const pa = usePrinter((s) => s.status.extruder?.pressure_advance as number)
  const label = t('control.extruder.pressure_advance')
  return (
    <Tile icon={<Spline size={14} />} label={label}>
      <Stepper disabled={!ready} label={label} value={pa} step={0.001} min={0} max={2} digits={3} onChange={(v) => send(gcode`SET_PRESSURE_ADVANCE ADVANCE=${v}`)} />
    </Tile>
  )
}

function FanTile({ obj, label, p }: { obj: string; label: string; p: number }) {
  const ready = useKlippyReady()
  const speed = usePrinter((s) => Math.round(((s.status[obj]?.speed as number | undefined) ?? 0) * 100))
  const set = (pct: number) => {
    const s255 = Math.round((Math.min(100, Math.max(0, pct)) / 100) * 255)
    send(p < 0 ? (s255 ? gcode`M106 S${s255}` : 'M107') : gcode`M106 P${p} S${s255}`)
  }
  return (
    <Tile icon={<Fan size={14} />} label={label}>
      <Stepper disabled={!ready} label={label} value={speed} step={10} min={0} max={100} unit="%" onChange={set} />
    </Tile>
  )
}
