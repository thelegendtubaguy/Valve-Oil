// Editing what this printer measured of a filament: its max flow, and its pressure advance at each flow, typed or
// dragged on the curve. The measured values are kept by the printer, and Reset puts them back.
import { useState, type ReactNode } from 'react'
import { CancelButton, confirm, Dialog, Field, Notice, SectionLabel } from '../ui'
import { attempt } from '../toast'
import { useBusy } from '../../lib/browser'
import { optionalText, record } from '../../lib/json'
import { runGcode, useKlippyReady, usePrinter } from '../../state/printer'
import { useJobActive } from '../../state/job'
import { t } from '../../i18n'
import { fmtDate } from './bed-soak-format'
import { CurveChart } from './CurveChart'
import { editCurve, type TypedPoints } from './curve-edit'
import { hotendName } from './hotend'
import { useHotends } from './HotendChoice'
import { editMeasured, FLOW_RANGE, KIND_TEXT, resetMeasured, type Measured, type MeasuredFilament } from './filament-measure'

/** "245 °C · Dec 27, 2026 · Edited" */
export const measuredAt = (m: Measured) => [m.temp != null && `${m.temp} °C`, m.at != null && fmtDate(m.at), m.edited && t('box.filaments.origin.edited')].filter(Boolean).join(' · ')

const decimal = (text: string) => (text.trim() ? Number(text.trim().replace(',', '.')) : NaN)

/** `hotends` chooses which hotend's values are shown, where the filament was measured with several. The title names it otherwise. */
export function MeasuredDialog({ filament, onClose, hotends }: { filament: MeasuredFilament; onClose: () => void; hotends?: ReactNode }) {
  const { name, advance, flow } = filament
  const { all } = useHotends()
  const hotend = !hotends && all.find((h) => h.id === filament.hotend)
  const ready = useKlippyReady()
  const prints = useJobActive()
  // The running print follows an edit of the filament it has loaded, for the hotend it prints with.
  const { loaded, fitted, measuring } = usePrinter((s) => {
    const status = s.status.vo_pressure_curve
    return { loaded: optionalText(record(status?.filament).id), fitted: optionalText(status?.hotend), measuring: status?.running === true }
  })
  const [typedFlow, setTypedFlow] = useState<string | null>(null)
  const [typed, setTyped] = useState<TypedPoints>({})
  const [busy, whileBusy] = useBusy()

  // A max flow that's only a lower bound holds no print, so it isn't in the field as if it did.
  const savedFlow = flow && !flow.least ? String(flow.flow) : ''
  const flowText = typedFlow ?? savedFlow
  const flowChanged = flowText.trim() !== savedFlow
  const flowBad = flowChanged && !(decimal(flowText) >= FLOW_RANGE.min && decimal(flowText) <= FLOW_RANGE.max)
  const curve = advance && editCurve(advance.curve, typed)
  const curveChanged = Object.keys(typed).length > 0
  const bad = flowBad || !!curve?.points.some((p) => p.bad)
  const off = busy || !ready || measuring

  const run = async (command: string) => {
    if (await whileBusy(() => attempt(() => runGcode(command).then(() => true)))) onClose()
  }
  const save = () => {
    if (off || bad || !(flowChanged || curveChanged)) return
    void run(editMeasured(filament, { extra: curveChanged ? curve!.extra : undefined, flow: flowChanged ? decimal(flowText) : undefined }))
  }
  const reset = async () => {
    if (await confirm({ title: t('tune.filament.reset_title'), body: t('tune.filament.reset_body', { name }), confirm: t('common.reset'), danger: true })) void run(resetMeasured(filament))
  }
  const set = (at: number, text: string) => setTyped((now) => ({ ...now, [at]: text }))
  const range = (min: number, max: number) => <span className="text-[12px] text-bad">{t('box.filaments.edit.range', { min, max })}</span>

  return (
    <Dialog
      open
      onClose={onClose}
      size="wide"
      title={hotend ? `${name} · ${hotendName(hotend)}` : name}
      footer={
        <>
          {(advance?.edited || flow?.edited) && (
            <button type="button" className="btn mr-auto" disabled={off} onClick={() => void reset()}>
              {t('common.reset')}
            </button>
          )}
          <CancelButton onClick={onClose} />
          <button type="button" className="btn btn-primary" disabled={off || bad || !(flowChanged || curveChanged)} onClick={save}>
            {t('common.save')}
          </button>
        </>
      }
    >
      {/* The dialog can be opened from inside another one, whose form a submit here must not reach. */}
      <form className="grid grid-cols-1 gap-4" onSubmit={(e) => (e.preventDefault(), e.stopPropagation(), save())}>
        {hotends}
        {prints && loaded != null && loaded === filament.id && fitted === filament.hotend && <Notice tone="info">{t('tune.filament.edits_print')}</Notice>}
        {flow && (
          <section className="grid gap-1.5">
            <Heading kind="flow" of={flow} />
            <div className="grid max-w-[180px] gap-1.5">
              <span className="relative">
                <input className="field num pr-16! placeholder:text-ink-3" inputMode="decimal" autoComplete="off" maxLength={6} aria-label={t(KIND_TEXT.flow)} aria-invalid={flowBad} value={flowText} placeholder={flow.least ? `≥ ${flow.flow}` : undefined} onChange={(e) => setTypedFlow(e.target.value)} />
                <span className="pointer-events-none absolute top-1/2 right-3 -translate-y-1/2 text-ink-3">mm³/s</span>
              </span>
              {flowBad && range(FLOW_RANGE.min, FLOW_RANGE.max)}
            </div>
          </section>
        )}
        {advance && curve && (
          <section className="grid gap-2">
            <Heading kind="advance" of={advance} />
            <CurveChart curve={{ ...advance.curve, extra: curve.extra }} pa={null} edited={advance.edited || curveChanged} editing={{ points: curve.points, onDrag: set }} />
            <div className="grid grid-cols-[repeat(auto-fill,minmax(118px,1fr))] items-start gap-x-3 gap-y-2.5">
              {curve.points.map((p) => (
                <Field key={p.at} label={t('tune.filament.at_flow', { flow: p.flow })}>
                  <input className="field num" inputMode="decimal" autoComplete="off" maxLength={6} aria-invalid={p.bad} value={p.text} onChange={(e) => set(p.at, e.target.value)} />
                  {p.bad && range(p.min, p.max)}
                </Field>
              ))}
            </div>
          </section>
        )}
        {/* Enter saves from any field. */}
        <button type="submit" hidden />
      </form>
    </Dialog>
  )
}

const Heading = ({ kind, of }: { kind: keyof typeof KIND_TEXT; of: Measured }) => (
  <div className="flex flex-wrap items-baseline gap-x-3">
    <SectionLabel>{t(KIND_TEXT[kind])}</SectionLabel>
    <span className="num text-[12px] text-ink-3">{measuredAt(of)}</span>
  </div>
)
