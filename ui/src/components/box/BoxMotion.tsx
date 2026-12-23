// Valve Oil's Box load and unload motion: reads vo_box_motion and edits only through VO_BOX_MOTION. Every printer has
// the same settings, for all slots and for each slot.
import { useState } from 'react'
import { confirm, SectionLabel, Notice } from '../ui'
import { qidiBoxSlotLabel } from '../../qidi/qidi-box'
import { runGcode, usePrinter, useKlippyReady } from '../../state/printer'
import { boxMotion, boxMotionCommand, boxMotionResetCommand, motionBlank, motionDraftInvalid, motionOwn, motionSaved, motionSavedInvalid, type BoxMotion as Motion, type BoxMotionScope as Scope } from '../../state/box-model'
import { t, type MessageKey } from '../../i18n'
import { useJobActive } from '../../state/job'
import { errorText } from '../../lib/browser'

// The fields with a label (box.motion.labels.<field>); any other the module publishes shows its own name.
const LABELLED = new Set(['hub_speed', 'hub_accel', 'fast_length', 'fast_speed', 'approach_speed', 'load_accel', 'unload_extruder_length', 'unload_speed', 'unload_accel', 'park_length', 'park_speed', 'park_accel', 'feed_speed', 'feed_length'])

const label = (f: string) => (LABELLED.has(f) ? t(`box.motion.labels.${f}` as MessageKey) : f)
const key = (scope: Scope) => String(scope)

export function BoxMotion() {
  const raw = usePrinter((s) => s.status.vo_box_motion)
  const printing = useJobActive()
  const ready = useKlippyReady()
  const [open, setOpen] = useState<number | null>(null)
  const [drafts, setDrafts] = useState<Record<string, Record<string, string>>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [pending, setPending] = useState(false)

  const motion: Motion | null = boxMotion(raw)
  const locked = pending || printing || !ready

  if (!motion) return null

  const slots = Object.keys(motion.slots)
    .map(Number)
    .sort((a, b) => a - b)
  const limitText = (f: string) => {
    const l = motion.limits[f]
    return `${l.min}–${l.max} ${l.unit}`.trim()
  }

  // The refused command's reason comes back with the request, so it's shown beside the fields.
  const run = async (scope: Scope, script: string, ask?: string) => {
    if (locked) return
    if (ask && !(await confirm({ title: t('box.motion.title'), body: ask, confirm: t('common.reset'), danger: true }))) return
    setPending(true)
    setErrors(({ [key(scope)]: _, ...rest }) => rest)
    try {
      await runGcode(script)
      setDrafts(({ [key(scope)]: _, ...rest }) => rest)
    } catch (e) {
      setErrors((x) => ({ ...x, [key(scope)]: errorText(e) }))
    }
    setPending(false)
  }
  const toggle = (slot: number) => {
    if (open != null) {
      setDrafts(({ [key(open)]: _, ...rest }) => rest)
      setErrors(({ [key(open)]: _, ...rest }) => rest)
    }
    setOpen(open === slot ? null : slot)
  }

  // Called as a function, not a component, so the inputs keep focus across renders.
  const fields = (scope: Scope) => {
    const d = drafts[key(scope)] ?? {}
    const saved = motionSaved(motion, scope)
    return (
      <div className="grid grid-cols-2 gap-x-2.5 gap-y-2 sm:grid-cols-3 md:grid-cols-4">
        {motion.fields.map((f) => {
          const bad = !(f in d) && motionSavedInvalid(motion, f, saved[f])
          const value = f in d ? d[f] : saved[f] != null && !bad ? String(saved[f]) : ''
          const wrong = f in d && motionDraftInvalid(motion, f, d[f])
          return (
            <label key={f} className="grid min-w-0 content-start gap-1">
              <span className="lbl truncate">{label(f)}</span>
              <span className="relative">
                <input
                  className="field num pr-12"
                  style={wrong || bad ? { boxShadow: 'inset 0 0 0 1.5px var(--crimson)' } : undefined}
                  type="number"
                  inputMode="numeric"
                  disabled={locked}
                  placeholder={String(motionBlank(motion, scope, f) ?? '')}
                  value={value}
                  onChange={(e) => setDrafts((x) => ({ ...x, [key(scope)]: { ...x[key(scope)], [f]: e.target.value } }))}
                />
                <span className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 text-[12px] font-semibold text-ink-3">{motion.limits[f].unit}</span>
              </span>
              {(bad || wrong) && <span className="text-[11px] text-bad">{bad ? t('box.motion.saved_invalid', { value: String(saved[f]) }) : t('box.motion.whole_number', { range: limitText(f) })}</span>}
            </label>
          )
        })}
      </div>
    )
  }

  // A scope's fields, the reason its last change was refused, and its Reset, when something is saved, and Apply.
  const editor = (scope: Scope, hint: string, reset: string, ask: string) => {
    const command = boxMotionCommand(motion, scope, drafts[key(scope)] ?? {})
    const resetScript = boxMotionResetCommand(motion, scope)
    return (
      <>
        <div className="text-[12.5px] text-ink-3">{hint}</div>
        {fields(scope)}
        {errors[key(scope)] && (
          <Notice tone="bad" icon={false} role="alert">
            {errors[key(scope)]}
          </Notice>
        )}
        <div className="flex flex-wrap justify-end gap-2">
          {resetScript && (
            <button className="btn btn-sm btn-ghost" disabled={locked} onClick={() => run(scope, resetScript, ask)}>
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

  // A slot's own values, which differ from the settings for all slots.
  const summary = (slot: number) => {
    const own = motionOwn(motion, slot)
    if (!own.length) return t('box.motion.slot_same')
    const saved = motion.slots[slot].settings
    return own.map((f) => (
      <span key={f} className="mr-3 inline-block whitespace-nowrap">
        {label(f)} <b className="text-accent-ink">{String(saved[f])}</b> {motion.limits[f].unit}
      </span>
    ))
  }

  return (
    <div className="grid gap-2.5">
      <SectionLabel>{t('box.motion.title')}</SectionLabel>
      {motion.problems.map((n) => (
        <div key={n} className="text-[12.5px] text-warn">
          {n}
        </div>
      ))}
      {locked && !pending && <div className="text-[12.5px] text-ink-3">{t('box.motion.locked')}</div>}
      {editor('all', t('box.motion.global_hint'), t('common.reset'), t('box.motion.reset_all_confirm'))}
      {slots.length > 0 && (
        <div className="grid">
          {slots.map((slot) => (
            <div key={slot} className="border-t border-line py-2.5">
              <div className="flex items-center gap-2">
                <b>{qidiBoxSlotLabel(slot)}</b>
                <span className="min-w-0 flex-1 text-[12.5px] text-ink-2">{summary(slot)}</span>
                <button className="btn btn-sm btn-ghost" onClick={() => toggle(slot)}>
                  {open === slot ? t('common.close') : t('common.edit')}
                </button>
              </div>
              {open === slot && <div className="mt-2.5 grid gap-2.5">{editor(slot, t('box.motion.slot_hint'), t('box.motion.reset_slot'), t('box.motion.reset_slot_confirm', { slot: qidiBoxSlotLabel(slot) }))}</div>}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
