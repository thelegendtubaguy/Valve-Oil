// The distances a Box load is made of, drawn between the Box, the hub, and the toolhead, and set right where they're
// drawn: how far behind the hub filament parks, and the fast and slow pushes that share the way from the hub to the
// toolhead. They're VO_BOX_MOTION's values for all slots, as in the Box settings (../BoxMotion.tsx).
import { useState, type ReactNode } from 'react'
import { RotateCcw, Ruler } from 'lucide-react'
import { Card, Notice } from '../../ui'
import { errorText } from '../../../lib/browser'
import { qidiBoxSlotLabel } from '../../../qidi/qidi-box'
import type { SlotLoads } from '../../../state/box-flows'
import { boxMotion, boxMotionCommand, boxMotionFieldResetCommand, listAnd, motionDraftInvalid, motionOwn, type BoxMotion } from '../../../state/box-model'
import { useJobActive } from '../../../state/job'
import { runGcode, useKlippyReady, usePrinter } from '../../../state/printer'
import { t } from '../../../i18n'
import { mm } from './labels'

const middle = (values: number[]) => (values.length ? [...values].sort((a, b) => a - b)[Math.floor(values.length / 2)] : null)

/** The fast push of a load now: the one saved for all slots, or the usual of what the printer set for each slot. */
const automaticFast = (motion: BoxMotion) => middle(Object.values(motion.slots).flatMap((s) => s.measured.fast_length ?? [])) ?? motion.defaults.fast_length

export function LoadDistances({ loads }: { loads: SlotLoads[] }) {
  const motion = boxMotion(usePrinter((s) => s.status.vo_box_motion))
  const printing = useJobActive()
  const ready = useKlippyReady()
  // What's typed: the slow push is what the fast one leaves of the way, so typing one sets the other.
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [slowDraft, setSlowDraft] = useState<string | null>(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  if (!motion || !('fast_length' in motion.limits) || !('park_length' in motion.limits)) return null

  const pushes = loads.flatMap((s) => s.push)
  const way = middle(pushes)
  const saved = (f: string) => typeof motion.settings[f] === 'number'
  const uses: Record<string, number> = { park_length: motion.effective.park_length, fast_length: saved('fast_length') ? motion.effective.fast_length : automaticFast(motion) }
  const shown = (f: string) => drafts[f] ?? String(uses[f])
  const fast = Number(shown('fast_length'))
  const slow = slowDraft ?? (way == null || !Number.isFinite(fast) ? '' : String(Math.max(0, Math.round(way - fast))))
  const locked = pending || printing || !ready
  const changed = Object.fromEntries(Object.entries(drafts).filter(([f, v]) => v.trim() !== String(uses[f])))
  const command = Object.keys(changed).length ? boxMotionCommand(motion, 'all', changed) : ''
  const own = Object.keys(motion.slots).map(Number).filter((slot) => motionOwn(motion, slot).some((f) => f in uses))

  const type = (f: string, v: string) => {
    setSlowDraft(null)
    setDrafts((d) => ({ ...d, [f]: v }))
  }
  const typeSlow = (v: string) => {
    setSlowDraft(v)
    const n = Number(v)
    setDrafts((d) => ({ ...d, fast_length: v.trim() === '' || !Number.isFinite(n) || way == null ? '' : String(Math.round(way - n)) }))
  }
  const clear = () => (setDrafts({}), setSlowDraft(null), setError(null))
  const run = async (script: string) => {
    setPending(true)
    setError(null)
    try {
      await runGcode(script)
      clear()
    } catch (e) {
      setError(errorText(e))
    }
    setPending(false)
  }

  const field = (f: 'park_length' | 'fast_length', name: string, automatic: string | null) => {
    const back = f === 'fast_length' ? automaticFast(motion) : motion.defaults[f]
    const limit = motion.limits[f]
    return (
      <Field
        name={name}
        value={shown(f)}
        onType={(v) => type(f, v)}
        locked={locked}
        wrong={motionDraftInvalid(motion, f, shown(f)) ? t('box.motion.whole_number', { range: `${limit.min}–${limit.max} mm` }) : null}
        note={!saved(f) && !(f in changed) ? automatic : null}
        reset={saved(f) && back != null ? { label: t('box.motion.reset_field', { name, value: `${back} mm` }), run: () => run(boxMotionFieldResetCommand('all', f)) } : null}
      />
    )
  }

  return (
    <Card title={t('flows.lengths.title')} icon={<Ruler size={14} />}>
      <div className="ld">
        <div className="ld-grid">
          <div className="ld-total num">
            <span>{t('flows.lengths.way')}</span>
            <b>{way == null ? t('flows.lengths.not_measured') : t('flows.distance', { mm: mm(way) })}</b>
            {way != null && <span className="ld-count">{t('flows.lengths.measured', { count: pushes.length })}</span>}
            <i />
          </div>
          <BoxSymbol />
          <span className="ld-lead" />
          <span className="ld-seg park" />
          <Stop name={t('box.path.hub')}>
            <path d="M-9,-7.5C-2,-7.5 -3,0 3,0H9M-9,-2.5C-4,-2.5 -4,0 3,0M-9,2.5C-4,2.5 -4,0 3,0M-9,7.5C-2,7.5 -3,0 3,0" />
          </Stop>
          <span className="ld-seg fast" />
          <span className="ld-seg slow" />
          <Stop name={t('box.path.toolhead')} last>
            <path d="M-7,-9H7V1H-7ZM-4,1V4L-1.5,8.5H1.5L4,4V1M-7,-4H7" />
          </Stop>
          <div className="ld-field park">{field('park_length', t('flows.lengths.parked'), null)}</div>
          <div className="ld-field fast">{field('fast_length', t('flows.lengths.fast'), t('flows.lengths.automatic'))}</div>
          <div className="ld-field slow">
            <Field name={t('flows.lengths.slow')} value={slow} onType={typeSlow} locked={locked || way == null} wrong={null} note={null} reset={null} />
          </div>
        </div>
      </div>
      <div className="mt-3 grid grid-cols-1 gap-2.5 empty:hidden">
        {way != null && fast >= way && <Notice tone="warn">{t('flows.lengths.full_speed')}</Notice>}
        {own.length > 0 && <div className="text-[12.5px] text-ink-2">{t('flows.lengths.own', { slots: listAnd(own.map(qidiBoxSlotLabel)) })}</div>}
        {printing && ready && <div className="text-[12.5px] text-ink-2">{t('flows.lengths.printing')}</div>}
        {error && (
          <Notice tone="bad" icon={false} role="alert">
            {error}
          </Notice>
        )}
        {(command == null || command !== '') && (
          <div className="flex justify-end gap-2">
            <button type="button" className="btn btn-sm btn-ghost" disabled={pending} onClick={clear}>
              {t('common.cancel')}
            </button>
            <button type="button" className="btn btn-sm btn-primary" disabled={locked || !command} onClick={() => command && run(command)}>
              {t('common.apply')}
            </button>
          </div>
        )}
      </div>
    </Card>
  )
}

type FieldProps = { name: string; value: string; onType: (value: string) => void; locked: boolean; wrong: string | null; note: string | null; reset: { label: string; run: () => void } | null }

function Field({ name, value, onType, locked, wrong, note, reset }: FieldProps) {
  return (
    <>
      <label>
        <span className="ld-name">{name}</span>
        <span className="relative block">
          <input className="field num pr-11" type="number" inputMode="numeric" value={value} disabled={locked} aria-invalid={!!wrong} style={wrong ? { boxShadow: 'inset 0 0 0 1.5px var(--crimson)' } : undefined} onChange={(e) => onType(e.target.value)} />
          <span className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 text-[12px] font-semibold text-ink-3">mm</span>
        </span>
      </label>
      {reset && (
        <button type="button" className="iconbtn h-7 w-7" disabled={locked} title={reset.label} aria-label={reset.label} onClick={reset.run}>
          <RotateCcw size={13} />
        </button>
      )}
      {(wrong ?? note) && <span className={`ld-note ${wrong ? 'text-bad' : 'text-ink-3'}`}>{wrong ?? note}</span>}
    </>
  )
}

/** A Box with four spools, one of them feeding the line. */
const BoxSymbol = () => (
  <svg className="ld-box" viewBox="0 0 150 92" aria-hidden>
    <rect x={1} y={1} width={148} height={90} rx={12} className="ld-shell" />
    <rect x={8} y={8} width={134} height={62} rx={7} className="ld-window" />
    {[0, 1, 2, 3].map((i) => (
      <g key={i} transform={`translate(${17 + i * 32} 14)`} className={i === 3 ? 'ld-spool on' : 'ld-spool'}>
        <rect x={3} y={4} width={14} height={42} />
        {[9, 14, 19, 24, 29, 34, 39].map((y) => (
          <path key={y} d={`M3,${y}H17`} />
        ))}
        <rect x={0} y={0} width={4} height={50} rx={2} className="ld-flange" />
        <rect x={16} y={0} width={4} height={50} rx={2} className="ld-flange" />
      </g>
    ))}
  </svg>
)

const Stop = ({ name, last, children }: { name: string; last?: boolean; children: ReactNode }) => (
  <span className={last ? 'ld-stop last' : 'ld-stop'}>
    <svg viewBox="-14 -14 28 28" aria-hidden>
      {children}
    </svg>
    <b>{name}</b>
  </span>
)
