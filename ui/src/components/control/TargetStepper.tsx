import { useState } from 'react'
import { toast } from '../toast'
import { targetError, targetSteps, type TargetRange } from './heaters'
import { draftKeys } from './common'
import { useStepBurst } from './step-burst'
import { t } from '../../i18n'

/**
 * − target + for a heater. 0 is off and always allowed; other targets stay within the heater's range. − and + step
 * through off, the lowest target, each multiple of the step, and the highest target (see targetSteps), and + from off
 * starts at a usual target for that heater.
 */
export function TargetStepper({
  target,
  range,
  onSet,
  step = 5,
  start = 40,
  label,
  size = 'md',
  disabled,
}: {
  target: number
  range: TargetRange
  onSet: (t: number) => void
  step?: number
  /** Where + from off starts. */
  start?: number
  label: string
  size?: 'md' | 'lg'
  disabled?: boolean
}) {
  const [draft, setDraft] = useState<string | null>(null)
  // Quick clicks each count, and go to the printer as one target once they stop.
  const { burst, shown } = useStepBurst(Math.round(target), onSet)
  const cur = shown
  const { down, up } = targetSteps(burst.base(Math.round(target)), range, step, start)
  const check = (v: number) => {
    const err = targetError(v, range)
    if (err) toast(err, 'error')
    return !err
  }
  const click = (v: number | null) => v != null && check(v) && burst.click(v)
  const commit = () => {
    if (draft == null) return
    const v = Number(draft)
    setDraft(null)
    if (draft.trim() === '' || v === cur) return
    if (!check(Math.round(v))) return
    burst.cancel()
    onSet(Math.round(v))
  }
  const big = size === 'lg'
  return (
    <div className="flex items-center gap-1.5">
      <button type="button" className={`pm ${big ? 'h-11! w-11! text-[20px]' : ''}`} disabled={disabled || down == null} onClick={() => click(down)} aria-label={t('common.lower_named', { name: label })}>
        −
      </button>
      <div className="relative min-w-0 flex-1">
        <input
          className={`field num text-center font-bold ${big ? 'h-11 text-[20px]' : 'h-[34px] text-[16px]'} ${cur > 0 ? 'text-accent-ink' : ''}`}
          inputMode="numeric"
          aria-label={t('control.target_stepper.target', { name: label })}
          disabled={disabled || (range.locked && cur === 0)}
          value={draft ?? (cur > 0 ? String(cur) : t('common.off'))}
          onFocus={(e) => (setDraft(String(cur)), e.target.select())}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commit}
          onKeyDown={draftKeys(setDraft)}
        />
        {cur > 0 && draft == null && <span className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 text-[12px] font-semibold text-ink-3">°C</span>}
      </div>
      <button type="button" className={`pm ${big ? 'h-11! w-11! text-[20px]' : ''}`} disabled={disabled || up == null} onClick={() => click(up)} aria-label={t('common.raise_named', { name: label })}>
        +
      </button>
    </div>
  )
}

/** Where + starts a heater that's off: a usual first target for each. */
export function startTarget(obj: string) {
  return obj === 'extruder' ? 200 : obj === 'heater_bed' ? 60 : obj.includes('heater_box') ? 45 : 40
}
