// What stands in for the pressure advance value while Klipper uses a filament's pressure curve
// (klipper/klippy/kinematics/extruder.py). The value Klipper reports then isn't used, so it isn't shown.
import { Spline, Waves } from 'lucide-react'
import { useKlippyReady, usePrinter } from '../../state/printer'
import { useJobActive } from '../../state/job'
import { t } from '../../i18n'
import { CurveSpark, useFlowNow } from '../tune/CurveChart'
import { paAt } from '../tune/curve-math'
import { useMeasuredHere } from '../tune/use-measured'
import { send } from './common'
import { curveInUse, flowLimit, holdToFlow, type FlowHold } from './pressure-curve'

/** The name of the filament whose curve is in use, '' for an unnamed one, or null when the print file's values are used. */
export const usePressureCurve = () => usePrinter((s) => curveInUse(s.status.extruder)?.name ?? null)

/** The curve in use, when this printer measured it, and the pressure advance it comes to at the flow being printed. */
function useCurveNow(name: string | null) {
  const { measured } = useMeasuredHere()
  const curve = name ? measured.find((m) => m.advance && m.name === name)?.advance?.curve : undefined
  const flow = useFlowNow()
  return { curve, now: curve && flow != null ? { flow, pa: paAt(curve, flow).toFixed(3) } : null }
}

/** The max flow prints are held to and, during a print, the way past it, or nothing without one. */
export function FlowLimit() {
  const { limit, hold } = usePrinter((s) => flowLimit(s.status.vo_pressure_curve) ?? { limit: null, hold: 'held' as FlowHold })
  const ready = useKlippyReady()
  const active = useJobActive()
  if (limit == null) return null
  const off = hold === 'off'
  // Every text takes its room, so no control moves under a finger as the print slows.
  const text = (of: FlowHold, ink: string, words: string) => <span aria-hidden={hold !== of} className={`[grid-area:1/1] ${hold === of ? ink : 'invisible'}`}>{words}</span>
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-2 rounded-xl px-3 py-2.5 [grid-column:-2/-1] shadow-[inset_0_0_0_1px_var(--line)]">
      <div className="grid min-w-[150px] flex-1 gap-0.5">
        <span className="flex min-w-0 items-center gap-2">
          <Waves size={15} className="flex-none text-accent-ink" />
          <b className="min-w-0 text-ink">{t('tune.help.max_flow.title')}</b>
        </span>
        <span className="num grid text-[12.5px]">
          {text('held', 'text-ink-2', `${limit} mm³/s`)}
          {text('slowing', 'font-semibold text-accent-ink', t('home.tune.flow_slowed', { flow: limit }))}
          {text('off', 'font-semibold text-ink', t('home.tune.flow_off'))}
        </span>
      </div>
      {active && (
        <button type="button" className="btn btn-sm" disabled={!ready} onClick={() => send(holdToFlow(off))}>
          {off ? t('home.tune.flow_hold', { flow: limit }) : t('home.tune.flow_let')}
        </button>
      )}
    </div>
  )
}

/** The pressure advance in use right now with this curve, which moves with the flow, or that a curve is in use. */
export function PressureAdvanceNow({ name }: { name: string }) {
  const { now } = useCurveNow(name)
  // i18n-ignore: PA is pressure advance, which stays in English
  return <>PA {now ? now.pa : t('control.extruder.curve').toLowerCase()}</>
}

/** The curve in use, drawn when the printer measured it, with the flow being printed running along it. */
export function PressureCurve({ name, disabled }: { name: string; disabled: boolean }) {
  const { curve, now } = useCurveNow(name)
  return (
    <div className="relative grid min-w-0 overflow-hidden rounded-xl bg-accent-tint shadow-[inset_0_0_0_1px_color-mix(in_oklab,var(--accent)_35%,transparent)]">
      <div className="flex flex-wrap items-start gap-x-4 gap-y-1.5 px-3 pt-2.5">
        <div className="grid min-w-[150px] flex-1 gap-1">
          <span className="flex min-w-0 items-center gap-2">
            <Spline size={15} className="flex-none text-accent-ink" />
            <b className="min-w-0 text-ink [overflow-wrap:anywhere]">{name ? t('control.extruder.curve_for', { name }) : t('control.extruder.curve')}</b>
          </span>
          <span className="text-[12.5px] text-ink-2">{t('control.extruder.curve_ignores_file')}</span>
        </div>
        {now && (
          <div className="num ml-auto grid justify-items-end gap-0.5">
            {/* i18n-ignore: a unit, and PA, which stays in English */}
            <span className="text-[28px] leading-none font-bold tracking-tight text-accent-ink"><span className="mr-1.5 text-[13px] font-semibold tracking-normal">PA</span>{now.pa}</span>
            <span className="text-[12.5px] text-ink-2">{now.flow.toFixed(1)} mm³/s</span>
          </div>
        )}
      </div>
      {curve && <CurveSpark curve={curve} live height={58} className="mx-1.5 mt-1" />}
      <button type="button" className={`btn btn-sm mx-3 mb-2.5 justify-self-start ${curve ? 'mt-2.5' : 'mt-1.5'}`} disabled={disabled} onClick={() => send('SET_PRESSURE_CURVE ENABLE=0')}>
        {t('control.extruder.use_file')}
      </button>
    </div>
  )
}
