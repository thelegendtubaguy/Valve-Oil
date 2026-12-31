// Valve Oil's Box load and unload motion, and how the Box feeds the loaded slot: reads vo_box_motion and edits only
// through VO_BOX_MOTION. Every printer has the same settings, for all slots and for each slot. The feed's can change
// during a print, which uses them from the next push.
import { useState } from 'react'
import { RotateCcw } from 'lucide-react'
import { confirm, SectionLabel, Notice } from '../ui'
import { qidiBoxSlotLabel } from '../../qidi/qidi-box'
import { runGcode, usePrinter, useKlippyReady } from '../../state/printer'
import { boxMotion, boxMotionCommand, boxMotionFieldResetCommand, boxMotionResetCommand, motionBlank, motionDraftInvalid, motionMeasured, motionOwn, motionSaved, motionSavedInvalid, type BoxMotion as Motion, type BoxMotionScope as Scope } from '../../state/box-model'
import { t, type MessageKey } from '../../i18n'
import { useJobActive } from '../../state/job'
import { errorText } from '../../lib/browser'

// The fields with a label (box.motion.labels.<field>); any other the module publishes shows its own name.
const LABELLED = new Set(['hub_speed', 'hub_accel', 'fast_length', 'fast_speed', 'approach_speed', 'load_accel', 'unload_extruder_length', 'unload_speed', 'unload_accel', 'park_length', 'park_speed', 'park_accel', 'feed_speed', 'feed_accel', 'feed_length'])

const label = (f: string) => (LABELLED.has(f) ? t(`box.motion.labels.${f}` as MessageKey) : f)
const key = (scope: Scope) => String(scope)
const isFeed = (f: string) => f.startsWith('feed_')

export function BoxMotion() {
  const raw = usePrinter((s) => s.status.vo_box_motion)
  const printing = useJobActive()
  const ready = useKlippyReady()
  const [open, setOpen] = useState<number | null>(null)
  const [drafts, setDrafts] = useState<Record<string, Record<string, string>>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [pending, setPending] = useState(false)

  const motion: Motion | null = boxMotion(raw)
  const locked = pending || !ready

  if (!motion) return null
  const fieldLocked = (f: string) => locked || (printing && !isFeed(f))
  // What Apply sends: while printing, only the feed's settings.
  const editable: Motion = printing ? { ...motion, fields: motion.fields.filter(isFeed) } : motion

  const slots = Object.keys(motion.slots)
    .map(Number)
    .sort((a, b) => a - b)
  const limitText = (f: string) => {
    const l = motion.limits[f]
    return `${l.min}–${l.max} ${l.unit}`.trim()
  }

  // The refused command's reason comes back with the request, so it's shown beside the fields. A reset of one `field`
  // keeps what's typed in the others.
  const run = async (scope: Scope, script: string, field?: string) => {
    if (locked) return
    setPending(true)
    setErrors(({ [key(scope)]: _, ...rest }) => rest)
    try {
      await runGcode(script)
      setDrafts(({ [key(scope)]: typed, ...rest }) => {
        if (!field) return rest
        const { [field]: _, ...others } = typed ?? {}
        return { ...rest, [key(scope)]: others }
      })
    } catch (e) {
      setErrors((x) => ({ ...x, [key(scope)]: errorText(e) }))
    }
    setPending(false)
  }
  const resetAll = async (scope: Scope, script: string, ask: string) => {
    if (await confirm({ title: t('box.motion.title'), body: ask, confirm: t('common.reset'), danger: true })) await run(scope, script)
  }
  const toggle = (slot: number) => {
    if (open != null) {
      setDrafts(({ [key(open)]: _, ...rest }) => rest)
      setErrors(({ [key(open)]: _, ...rest }) => rest)
    }
    setOpen(open === slot ? null : slot)
  }

  // Called as a function, not a component, so the inputs keep focus across renders.
  const fields = (scope: Scope, shown: string[]) => {
    const d = drafts[key(scope)] ?? {}
    const saved = motionSaved(motion, scope)
    return (
      <div className="grid grid-cols-2 gap-x-2.5 gap-y-2 sm:grid-cols-3 md:grid-cols-4">
        {shown.map((f) => {
          const bad = !(f in d) && motionSavedInvalid(motion, f, saved[f])
          const value = f in d ? d[f] : saved[f] != null && !bad ? String(saved[f]) : ''
          const wrong = f in d && motionDraftInvalid(motion, f, d[f])
          const reset = saved[f] != null && t('box.motion.reset_field', { name: label(f), value: `${motionBlank(motion, scope, f) ?? ''} ${motion.limits[f].unit}`.trim() })
          return (
            <div key={f} className="relative min-w-0">
              <label className="grid content-start gap-1">
                <span className={`lbl truncate ${reset ? 'pr-7' : ''}`}>{label(f)}</span>
                <span className="relative">
                  <input
                    className="field num pr-12"
                    style={wrong || bad ? { boxShadow: 'inset 0 0 0 1.5px var(--crimson)' } : undefined}
                    type="number"
                    inputMode="numeric"
                    disabled={fieldLocked(f)}
                    placeholder={String(motionBlank(motion, scope, f) ?? '')}
                    value={value}
                    onChange={(e) => setDrafts((x) => ({ ...x, [key(scope)]: { ...x[key(scope)], [f]: e.target.value } }))}
                  />
                  <span className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 text-[12px] font-semibold text-ink-3">{motion.limits[f].unit}</span>
                </span>
                {value === '' && motionMeasured(motion, scope, f) != null && <span className="text-[11px] text-ink-3">{t('box.motion.measured')}</span>}
                {(bad || wrong) && <span className="text-[11px] text-bad">{bad ? t('box.motion.saved_invalid', { value: String(saved[f]) }) : t('box.motion.whole_number', { range: limitText(f) })}</span>}
              </label>
              {/* Outside the label, whose clicks go to the field. */}
              {reset && (
                <button type="button" className="iconbtn absolute -top-1 right-0 h-6 w-6" disabled={fieldLocked(f)} title={reset} aria-label={reset} onClick={() => run(scope, boxMotionFieldResetCommand(scope, f), f)}>
                  <RotateCcw size={13} />
                </button>
              )}
            </div>
          )
        })}
      </div>
    )
  }

  // A scope's fields, the feed's apart, the reason its last change was refused, and its Reset, when something is saved
  // and no print runs, and Apply.
  const editor = (scope: Scope, hint: string, reset: string, ask: string) => {
    const command = boxMotionCommand(editable, scope, drafts[key(scope)] ?? {})
    const resetScript = printing ? null : boxMotionResetCommand(motion, scope)
    const feed = motion.fields.filter(isFeed)
    return (
      <>
        <div className="text-[12.5px] text-ink-3">{hint}</div>
        {fields(scope, motion.fields.filter((f) => !isFeed(f)))}
        {feed.length > 0 && (
          <>
            <div className="font-semibold">{t('box.motion.feed_title')}</div>
            {fields(scope, feed)}
            {feed.includes('feed_length') && <Notice tone="warn">{t('box.motion.feed_length_warning', { value: `${motion.defaults.feed_length} mm` })}</Notice>}
          </>
        )}
        {errors[key(scope)] && (
          <Notice tone="bad" icon={false} role="alert">
            {errors[key(scope)]}
          </Notice>
        )}
        <div className="flex flex-wrap justify-end gap-2">
          {resetScript && (
            <button className="btn btn-sm btn-ghost" disabled={locked} onClick={() => resetAll(scope, resetScript, ask)}>
              {reset}
            </button>
          )}
          <button className="btn btn-sm btn-primary" disabled={locked || !command} onClick={() => command && run(scope, command)}>
            {t('common.apply')}
          </button>
        </div>
      </>
    )
  }

  // A slot's own values and what the printer measured for it, which differ from the settings for all slots.
  const summary = (slot: number) => {
    const own = motionOwn(motion, slot)
    const measured = motion.fields.filter((f) => !own.includes(f) && motionMeasured(motion, slot, f) != null)
    if (!own.length && !measured.length) return t('box.motion.slot_same')
    const saved = motion.slots[slot].settings
    return [...own, ...measured].map((f) => (
      <span key={f} className="mr-3 inline-block whitespace-nowrap">
        {label(f)} <b className={own.includes(f) ? 'text-accent-ink' : ''}>{String(own.includes(f) ? saved[f] : motionMeasured(motion, slot, f))}</b> {motion.limits[f].unit}
        {!own.includes(f) && <span className="text-ink-3"> {t('box.motion.measured_short')}</span>}
      </span>
    ))
  }

  return (
    <div className="grid grid-cols-1 gap-2.5">
      <SectionLabel>{t('box.motion.title')}</SectionLabel>
      {motion.problems.map((n) => (
        <div key={n} className="text-[12.5px] text-warn">
          {n}
        </div>
      ))}
      {printing && ready && <div className="text-[12.5px] text-ink-3">{t('box.motion.locked')}</div>}
      {editor('all', t('box.motion.global_hint'), t('common.reset'), t('box.motion.reset_all_confirm'))}
      {slots.length > 0 && (
        <div className="grid grid-cols-1">
          {slots.map((slot) => (
            <div key={slot} className="border-t border-line py-2.5">
              <div className="flex items-center gap-2">
                <b>{qidiBoxSlotLabel(slot)}</b>
                <span className="min-w-0 flex-1 text-[12.5px] text-ink-2">{summary(slot)}</span>
                <button className="btn btn-sm btn-ghost" onClick={() => toggle(slot)}>
                  {open === slot ? t('common.close') : t('common.edit')}
                </button>
              </div>
              {open === slot && <div className="mt-2.5 grid grid-cols-1 gap-2.5">{editor(slot, t('box.motion.slot_hint'), t('box.motion.reset_slot'), t('box.motion.reset_slot_confirm', { slot: qidiBoxSlotLabel(slot) }))}</div>}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
