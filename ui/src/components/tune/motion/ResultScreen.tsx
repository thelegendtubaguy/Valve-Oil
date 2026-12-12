// Motion's main area while a Shake&Tune tool is picked and nothing runs: the tool's opened run, or what to do first.
// Input shaper leads with what the printer uses and lets each axis switch between the run's recommended shapers.
import { memo, useState } from 'react'
import { Check, CircleCheck, Download, Info, Trash2, TriangleAlert } from 'lucide-react'
import { confirm, Loading, Segmented, Spinner } from '../../ui'
import { attempt } from '../../toast'
import { send } from '../../control/common'
import { useObject } from '../../../state/printer'
import { fmtDateTime } from '../bed-soak-format'
import { Banner } from '../common'
import { ConsoleSummary, InputShaperDetails, ResultWarnings, ShakeTuneResultView } from '../ShakeTuneResults'
import { applyShaperCommand, usesShaper, type FittedShaper, type InputShaperData, type ResultRun, type ShakeTuneResult, type ShaperInUse } from '../shaketune'
import { TOOL_ICONS, toolName } from './ToolRail'
import { deleteResult, resultUrl, useRunResults } from './results'
import type { MotionTool } from './motion-tools'
import { locale, t, type MessageKey } from '../../../i18n'

type ToolId = Exclude<MotionTool, 'live'>
type Shapers = Partial<Record<'x' | 'y', ShaperInUse>>

const fmtShaper = (type: string, freq: number) => t('motion.shaper.value', { type: type.toUpperCase(), freq: freq.toFixed(1) })

export const ResultScreen = memo(function ResultScreen({ tool, run, busy, shapers, onDeleted }: { tool: ToolId; run: ResultRun | null; busy: boolean; shapers: Shapers; onDeleted: () => void }) {
  return (
    <div className="motion-screen motion-result">
      <div className="motion-toolbar">
        <span className="motion-tag flex items-center gap-1.5">
          {TOOL_ICONS[tool]}
          {toolName(tool)}
        </span>
        {run && <span className="motion-stat num">{t('motion.result.run', { time: fmtDateTime(run.time / 1000), axes: runAxes(run) })}</span>}
        <span className="flex-1" />
        {run && <RunActions run={run} onDeleted={onDeleted} />}
      </div>
      {tool === 'input_shaper' && <InUse shapers={shapers} />}
      {!run ? <Empty tool={tool} /> : tool === 'input_shaper' ? <ShaperRun run={run} busy={busy} shapers={shapers} /> : <OneResult path={run.entries[0].path} />}
    </div>
  )
})

/** The axes a run measured, in words; '' for a tool without axes. */
export function runAxes(run: ResultRun): string {
  if (run.axes.length === 2) return t('motion.result.axes_both')
  if (run.axes.length === 1) return t('motion.result.axis_label', { axis: run.axes[0].toUpperCase() })
  return run.entries[0].label ?? ''
}

function RunActions({ run, onDeleted }: { run: ResultRun; onDeleted: () => void }) {
  const remove = async () => {
    const names = run.entries.map((e) => e.filename).join(', ')
    if (await confirm({ title: t('tune.shaketune.delete_title'), body: t('tune.shaketune.delete_body', { name: names }), confirm: t('common.delete'), danger: true })) {
      await attempt(async () => {
        for (const e of run.entries) await deleteResult(e.path)
      })
      onDeleted()
    }
  }
  return (
    <span className="flex items-center gap-1">
      {run.entries.map((e) => (
        <a key={e.path} className={`iconbtn ${run.entries.length > 1 ? "w-auto! grid-flow-col gap-0.5 px-1.5" : ""}`} href={resultUrl(e.path)} download={e.filename} title={t('tune.shared.download')} aria-label={t('tune.shaketune.download_named', { name: e.filename })}>
          <Download size={16} />
          {run.entries.length > 1 && <span className="text-[11px] font-bold">{e.label?.toUpperCase()}</span>}
        </a>
      ))}
      <button type="button" className="iconbtn" title={t('common.delete')} aria-label={t('common.delete')} onClick={remove}>
        <Trash2 size={16} />
      </button>
    </span>
  )
}

function Empty({ tool }: { tool: ToolId }) {
  return (
    <div className="grid place-items-center px-4 py-16 text-center">
      <p className="m-0 max-w-[46ch] text-[14px] text-ink-2">{t(`motion.empty.${tool}` as MessageKey)}</p>
    </div>
  )
}

function OneResult({ path }: { path: string }) {
  const state = useRunResults([path])
  if (!state) return <Loading className="py-16" />
  if (state.error) return <Banner>{state.error}</Banner>
  return state.results[0] ? <ShakeTuneResultView result={state.results[0]} /> : null
}

// ---------------------------------------------------------------- input shaper

/** What each axis uses now, and whether it's saved to printer.cfg. */
function InUse({ shapers }: { shapers: Shapers }) {
  const cf = useObject('configfile')
  const pending = pendingShaperAxes(cf)
  const axes = (['x', 'y'] as const).filter((a) => shapers[a])
  if (!axes.length) return null
  return (
    <div className="motion-inuse">
      <span className="section-label">{t('motion.shaper.in_use')}</span>
      {axes.map((a) => (
        <span key={a} className="num">
          <b>{a.toUpperCase()}</b> {shapers[a]!.freq > 0 ? fmtShaper(shapers[a]!.type, shapers[a]!.freq) : t('common.off')}
          {pending.has(a) && <span className="ml-1.5 text-[12px] font-semibold text-warn">{t('motion.shaper.not_saved')}</span>}
        </span>
      ))}
    </div>
  )
}

function pendingShaperAxes(cf: Record<string, unknown>): Set<'x' | 'y'> {
  const items = ((cf.save_config_pending_items as Record<string, Record<string, unknown> | null> | undefined) ?? {}).input_shaper
  const out = new Set<'x' | 'y'>()
  if (items === null) return new Set(['x', 'y'])
  for (const key of Object.keys(items ?? {})) {
    const axis = key.slice(-2)
    if (axis === '_x' || axis === '_y') out.add(axis[1] as 'x' | 'y')
  }
  return out
}

type AxisResult = { axis: 'x' | 'y'; result: ShakeTuneResult; data: InputShaperData }

function ShaperRun({ run, busy, shapers }: { run: ResultRun; busy: boolean; shapers: Shapers }) {
  const state = useRunResults(run.entries.map((e) => e.path))
  const cf = useObject('configfile')
  const [shown, setShown] = useState<'x' | 'y' | null>(null)
  if (!state) return <Loading className="py-16" />
  if (state.error) return <Banner>{state.error}</Banner>
  const axes: AxisResult[] = []
  state.results.forEach((result) => {
    if (result?.tool === 'input_shaper' && (result.data.axis === 'x' || result.data.axis === 'y')) axes.push({ axis: result.data.axis, result, data: result.data })
  })
  if (!axes.length) return <Banner>{t('tune.shaketune.not_a_result')}</Banner>
  const current = axes.find((a) => a.axis === shown) ?? axes[0]
  const pending = pendingShaperAxes(cf)
  const used = axes.map((a) => [a.data.lowVibration, a.data.performance].some((s) => usesShaper(shapers[a.axis], s)))
  const allUsed = used.every(Boolean)
  const unsaved = axes.some((a) => pending.has(a.axis))
  return (
    <div className="grid gap-4">
      {allUsed && !unsaved ? (
        <div className="tone-good flex items-start gap-2 rounded-lg px-3 py-2.5">
          <CircleCheck size={16} className="mt-0.5 flex-none" />
          <span className="text-ink">{t('motion.shaper.done')}</span>
        </div>
      ) : allUsed ? (
        <div className="tone-warn flex flex-wrap items-center gap-2 rounded-lg px-3 py-2.5">
          <TriangleAlert size={16} className="flex-none" />
          <span className="flex-1 text-ink">{t('motion.shaper.unsaved')}</span>
          <button type="button" className="btn btn-sm btn-primary" disabled={busy} onClick={() => send('SAVE_CONFIG RESTART=0')}>
            {t('motion.shaper.save')}
          </button>
        </div>
      ) : (
        <div className="tone-info flex items-start gap-2 rounded-lg px-3 py-2.5">
          <Info size={16} className="mt-0.5 flex-none" />
          <span className="text-ink">{t('motion.shaper.not_used')}</span>
        </div>
      )}
      <div className={`grid gap-3 ${axes.length > 1 ? 'md:grid-cols-2' : ''}`}>
        {axes.map((a) => (
          <AxisChoice key={a.axis} axis={a.axis} data={a.data} inUse={shapers[a.axis]} busy={busy} />
        ))}
      </div>
      <div className="sep" />
      <div className="flex flex-wrap items-center gap-2">
        <span className="section-label">{t('motion.shaper.details')}</span>
        <span className="flex-1" />
        {axes.length > 1 && <Segmented label={t('motion.shaper.details')} value={current.axis} onChange={setShown} options={axes.map((a) => ({ value: a.axis, label: t('motion.result.axis_label', { axis: a.axis.toUpperCase() }) }))} />}
      </div>
      <ResultWarnings warnings={current.result.warnings} />
      <InputShaperDetails data={current.data} />
      {current.result.summary.length > 0 && <ConsoleSummary lines={current.result.summary} />}
    </div>
  )
}

/** One axis's recommended shapers: which one the printer uses, and a button to use another. */
function AxisChoice({ axis, data, inUse, busy }: { axis: 'x' | 'y'; data: InputShaperData; inUse: ShaperInUse | undefined; busy: boolean }) {
  const [sending, setSending] = useState<string | null>(null)
  const options: { key: string; label: string; hint: string; shaper: FittedShaper; recommended: boolean }[] = []
  if (data.lowVibration)
    options.push({
      key: 'low',
      label: data.performance ? t('tune.shaketune.for_low_vibrations') : t('tune.shaketune.best_shaper'),
      hint: data.performance ? t('motion.shaper.low_hint') : '',
      shaper: data.lowVibration,
      recommended: true,
    })
  if (data.performance) options.push({ key: 'perf', label: t('tune.shaketune.for_performance'), hint: t('motion.shaper.perf_hint'), shaper: data.performance, recommended: false })
  const matched = options.some((o) => usesShaper(inUse, o.shaper))
  const use = async (o: (typeof options)[number]) => {
    setSending(o.key)
    try {
      await send(applyShaperCommand(axis, o.shaper.name, o.shaper.freq, data.zeta, true))
    } finally {
      setSending(null)
    }
  }
  return (
    <div className="motion-axis-choice">
      <div className="flex flex-wrap items-baseline gap-x-2">
        <h4 className="m-0 text-[15px] font-bold">{t('motion.result.axis_label', { axis: axis.toUpperCase() })}</h4>
        <span className="num text-[12.5px] text-ink-3">
          {[data.fr != null ? t('motion.shaper.resonance', { freq: data.fr.toFixed(1) }) : null, data.zeta != null ? t('motion.shaper.damping', { zeta: data.zeta.toFixed(3) }) : null].filter(Boolean).join(' · ')}
        </span>
      </div>
      {options.map((o) => {
        const on = usesShaper(inUse, o.shaper)
        return (
          <div key={o.key} className={`motion-shaper-option ${on ? 'on' : ''}`}>
            <div className="grid min-w-0 gap-0.5">
              <span className="flex items-center gap-1.5 text-[12.5px] font-semibold text-ink-3">
                {o.label}
                {o.recommended && options.length > 1 && <span className="pill tone-accent">{t('motion.shaper.recommended')}</span>}
              </span>
              <span className="num text-[16px] font-bold">{fmtShaper(o.shaper.name, o.shaper.freq)}</span>
              <span className="text-[12px] text-ink-3">
                {[o.shaper.maxAccel != null ? t('motion.shaper.max_accel', { accel: Math.round(o.shaper.maxAccel).toLocaleString(locale()) }) : null, o.hint || null].filter(Boolean).join(' · ')}
              </span>
            </div>
            {on ? (
              <span className="pill tone-good flex-none">
                <Check size={13} /> {t('motion.shaper.in_use_badge')}
              </span>
            ) : (
              <button type="button" className="btn btn-sm flex-none" disabled={busy || !!sending} onClick={() => use(o)}>
                {sending === o.key ? <Spinner size={13} /> : null} {t('motion.shaper.use')}
              </button>
            )}
          </div>
        )
      })}
      {inUse && !matched && <div className="text-[12.5px] text-ink-3">{t('motion.shaper.now_using', { value: inUse.freq > 0 ? fmtShaper(inUse.type, inUse.freq) : t('common.off') })}</div>}
    </div>
  )
}
