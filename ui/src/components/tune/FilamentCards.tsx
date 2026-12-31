import { useState, type ReactNode } from 'react'
import { Check, FileText, Gauge, Pencil, Square, Trash2 } from 'lucide-react'
import { Card, confirm, Notice, Segmented, Spinner, Stepper } from '../ui'
import { attempt } from '../toast'
import { Spool } from '../Spool'
import { useBox } from '../../state/box'
import { client, useObject, usePrinter } from '../../state/printer'
import { qidiBoxSlotLabel } from '../../qidi/qidi-box'
import { send } from '../control/common'
import { usePressureCurve } from '../control/PressureCurve'
import { num } from '../../lib/json'
import { t, type MessageKey } from '../../i18n'
import { confirmedMove, usePrinterFlags } from './common'
import { CurveChart, CurveSpark } from './CurveChart'
import { paAt, sampleFlows } from './curve-math'
import { ForceChart } from './ForceChart'
import { HelpTip } from './HelpTip'
import { KIND_TEXT, MEASURE_STOP_METHOD, MEASURE_TEMP, measureCommand, measureStatus, removeMeasured, STAGE_TEXT, type Measured, type MeasuredFilament, type MeasureKind, type MeasureStatus } from './filament-measure'
import { hotendName, type Hotend } from './hotend'
import { HotendButton, useHotends } from './HotendChoice'
import { flowText } from './MeasuredChips'
import { measuredAt, MeasuredDialog } from './MeasuredDialog'

const CONFIRMS: Record<MeasureKind, MessageKey> = { advance: 'tune.filament.confirm_advance', flow: 'tune.filament.confirm_flow' }
const HELP = { advance: 'pressure_advance', flow: 'max_flow' } as const

/** The loaded filament, lit in its own color, with the fitted hotend and the temperature both measurements run at. */
function Hero({ status, temp, onTemp, max }: { status: MeasureStatus; temp: number; onTemp: ((temp: number) => void) | null; max: number }) {
  const box = useBox()
  const { filament } = status
  const slot = filament ? box.slots.find((s) => s.index === box.loadedSlot) : undefined
  const color = slot?.colors[0] ?? null
  return (
    <section className="card relative overflow-hidden" style={color ? { backgroundImage: `radial-gradient(75% 190% at 0% 0%, color-mix(in oklab, ${color} 24%, transparent), transparent 70%)` } : undefined}>
      <div className="flex flex-wrap items-center gap-x-5 gap-y-4">
        {slot && <Spool slot={slot} size={76} label={false} loaded />}
        <div className="grid min-w-[200px] flex-1 gap-1.5">
          <span className="section-label">{t('tune.filament.loaded')}</span>
          {filament ? <span className="text-[26px] leading-tight font-bold tracking-tight [overflow-wrap:anywhere]">{filament.name}</span> : <span className="text-ink-2">{t('tune.filament.needs_load')}</span>}
          {slot && (
            <span className="flex flex-wrap gap-1.5">
              <span className="chip">{qidiBoxSlotLabel(slot.index)}</span>
              {slot.type && <span className="chip">{slot.type}</span>}
            </span>
          )}
        </div>
        <div className="grid w-[230px] max-w-full grid-cols-1 gap-1.5">
          <span className="section-label">{t('tune.hotend.title')}</span>
          <HotendButton className="h-[34px]" />
        </div>
        {onTemp && (
          <label className="grid w-[170px] gap-1.5">
            <span className="section-label">{t('common.nozzle')}</span>
            <Stepper value={temp} onChange={onTemp} min={MEASURE_TEMP.min} max={max} step={5} unit="°C" label={t('common.nozzle')} />
          </label>
        )}
      </div>
    </section>
  )
}

/** The nozzle's temperature now, and what it's heating to. */
function NozzleTemp() {
  const { now, target } = usePrinter((s) => ({ now: num(s.status.extruder?.temperature), target: num(s.status.extruder?.target) ?? 0 }))
  if (now == null) return null
  return (
    <span className="num text-[20px] font-bold tracking-tight whitespace-nowrap" title={t('common.nozzle')}>
      {now.toFixed(0)}°{target > 0 && <span className="text-ink-3"> → {target.toFixed(0)}°</span>}
    </span>
  )
}

/** The measurement running: its stage, how far it is, and Stop, over the forces as they come in. */
function Running({ status }: { status: MeasureStatus }) {
  const [stopping, setStopping] = useState(false)
  const { stage, steps, kind } = status
  const stop = async () => {
    setStopping(true)
    if (!(await attempt(() => client.call(MEASURE_STOP_METHOD)))) setStopping(false)
  }
  return (
    <div className="grid gap-3">
      <div className="flex min-h-[52px] flex-wrap items-center gap-x-3.5 gap-y-1.5">
        <span className="flex min-w-[150px] flex-1 items-center gap-2.5">
          <Spinner size={18} />
          <span className="shimmer min-w-0 text-[20px] font-bold tracking-tight">{t(STAGE_TEXT[stage ?? 'measuring'])}</span>
        </span>
        <NozzleTemp />
        <button className="btn btn-sm btn-danger" disabled={stopping} onClick={stop}>
          {stopping ? <Spinner size={12} /> : <Square size={12} />} {stopping ? t('tune.phase.stopping') : t('common.stop')}
        </button>
      </div>
      <div className="bar live" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(status.progress * 100)}>
        <i style={{ width: `${status.progress * 100}%` }} />
      </div>
      <ForceChart steps={steps} held={null} columns={kind === 'flow'} />
    </div>
  )
}

/** One measurement's card, which is the running one while it runs. */
function Panel({ kind, status, pill, own, disabled, onStart, children }: { kind: MeasureKind; status: MeasureStatus; pill: ReactNode; own: Measured | null; disabled: boolean; onStart: (() => void) | null; children: ReactNode }) {
  const running = status.running && status.kind === kind
  return (
    <Card className="flex flex-col" title={t(KIND_TEXT[kind])} help={<HelpTip topic={HELP[kind]} />} aside={!running && pill}>
      <div className="flex flex-1 flex-col gap-3.5">
        {running ? <Running status={status} /> : children}
        {!running && (own || onStart) && (
          <div className="mt-auto flex min-h-9 flex-wrap items-center gap-3 border-t border-line pt-3">
            <span className="num flex-1 text-[12.5px] text-ink-3">{own && measuredAt(own)}</span>
            {onStart && (
              <button className={`btn ${own ? '' : 'btn-primary'}`} disabled={disabled} onClick={onStart}>
                <Gauge size={15} /> {own ? t('tune.filament.again') : t('tune.filament.measure')}
              </button>
            )}
          </div>
        )}
      </div>
    </Card>
  )
}

/** Where a chart goes once there's a measurement: an axis with nothing on it, and what measuring does. */
function Unmeasured({ kind }: { kind: MeasureKind }) {
  const topic = HELP[kind]
  return (
    <div className="grid min-h-[230px] flex-1 content-center justify-items-center gap-3 rounded-xl border border-dashed border-line-strong px-6 py-8 text-center">
      <svg width={132} height={62} viewBox="0 0 132 62" aria-hidden className="text-ink-3">
        <path d="M4 4V58H128" fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" opacity={0.5} />
        {kind === 'advance' ? (
          <path d="M4 58C16 34 44 18 124 10" fill="none" stroke="currentColor" strokeWidth={2.5} strokeDasharray="1 7" strokeLinecap="round" />
        ) : (
          [10, 18, 25, 32, 39, 45].map((h, i) => <rect key={h} x={14 + i * 19} y={57 - h} width={11} height={h} rx={3} fill="currentColor" opacity={0.16 + i * 0.05} />)
        )}
      </svg>
      <b className="text-[15px]">{t('tune.filament.not_here')}</b>
      <span className="max-w-[380px] text-ink-2">{t(`tune.help.${topic}.what`)}</span>
    </div>
  )
}

function Tiles({ curve }: { curve: NonNullable<MeasuredFilament['advance']>['curve'] }) {
  return (
    <div className="grid grid-cols-3 gap-2">
      {sampleFlows(curve).map((flow) => (
        <div key={flow} className="well grid gap-0.5 rounded-xl px-3 py-2">
          {/* i18n-ignore: PA is pressure advance, which stays in English */}
          <span className="text-[19px] font-bold tracking-tight"><span className="mr-1 text-[12px] font-semibold text-ink-3">PA</span>{paAt(curve, flow).toFixed(3)}</span>
          <span className="num text-[11.5px] text-ink-3">{t('tune.filament.at_flow', { flow })}</span>
        </div>
      ))}
    </div>
  )
}

function Measured({ filament, hotend, busy }: { filament: MeasuredFilament; hotend: Hotend | null; busy: boolean }) {
  const { advance, flow, name } = filament
  const [editing, setEditing] = useState(false)
  const remove = async () => {
    const changes = [advance && t('tune.filament.remove_body'), flow && !flow.least && t('tune.filament.remove_flow_body')].filter(Boolean)
    if (await confirm({ title: t('common.remove_named', { name: hotend ? `${name} · ${hotendName(hotend)}` : name }), body: changes.join(' ') || undefined, confirm: t('common.remove'), danger: true })) send(removeMeasured(filament))
  }
  const newest = [advance, flow].filter((m) => m != null).sort((a, b) => (b.at ?? 0) - (a.at ?? 0))[0]
  return (
    <div className="well relative grid min-w-0 content-between overflow-hidden rounded-xl">
      <div className="flex items-start gap-2 py-2.5 pr-2 pl-3.5">
        <span className="grid min-w-0 flex-1 gap-0.5">
          <span className="font-semibold [overflow-wrap:anywhere]">{name}</span>
          <span className="num text-[12px] text-ink-3">{newest && measuredAt(newest)}</span>
        </span>
        {flow && <span className="chip num mt-0.5">{flowText(flow)}</span>}
        <button className="iconbtn -my-1" title={t('common.edit_named', { name })} aria-label={t('common.edit_named', { name })} onClick={() => setEditing(true)}><Pencil size={15} /></button>
        {!busy && <button className="iconbtn -my-1" title={t('common.remove_named', { name })} aria-label={t('common.remove_named', { name })} onClick={remove}><Trash2 size={15} /></button>}
      </div>
      {advance ? <CurveSpark curve={advance.curve} height={52} /> : <span className="px-3.5 pb-3 text-[12.5px] text-ink-3">{t('tune.filament.no_curve')}</span>}
      {editing && <MeasuredDialog filament={filament} onClose={() => setEditing(false)} />}
    </div>
  )
}

/** Every filament measured with a hotend: the fitted one, or another chosen above them. */
function MeasuredList({ all, busy }: { all: MeasuredFilament[]; busy: boolean }) {
  const { all: hotends, fitted } = useHotends()
  const [chosen, setChosen] = useState<string | null>(null)
  const count = (h: Hotend) => all.filter((m) => m.hotend === h.id).length
  const listed = hotends.filter((h) => h.id === fitted?.id || count(h) > 0)
  const shown = listed.find((h) => h.id === chosen) ?? fitted
  if (!all.length) return null
  return (
    <Card title={t('tune.filament.measured_here')}>
      {listed.length > 1 && shown && (
        <div className="mb-3">
          <Segmented value={shown.id} label={t('tune.hotend.title')} onChange={setChosen} options={listed.map((h) => ({ value: h.id, label: <>{hotendName(h)} <span className="num text-ink-3">{count(h)}</span></> }))} />
        </div>
      )}
      <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,260px),1fr))] gap-2.5">
        {all.filter((m) => m.hotend === (shown?.id ?? null)).map((m) => <Measured key={`${m.hotend} ${m.key} ${m.name}`} filament={m} hotend={shown} busy={busy} />)}
      </div>
    </Card>
  )
}

/** What the printer measures of the loaded filament with its load cell, whether prints use it, and every filament measured. */
export function FilamentCards() {
  const status = measureStatus(useObject('vo_pressure_curve'))
  const { busy, printing } = usePrinterFlags()
  const using = usePressureCurve()
  const max = usePrinter((s) => Math.min(MEASURE_TEMP.max, s.heaterSettings.extruder?.max_temp ?? MEASURE_TEMP.max))
  const pa = usePrinter((s) => (typeof s.status.extruder?.pressure_advance === 'number' ? s.status.extruder.pressure_advance : null))
  const [chosen, setChosen] = useState<{ id: string; temp: number } | null>(null)
  const { filament, running, measured, all } = status
  const temp = (chosen && chosen.id === filament?.id ? chosen.temp : null) ?? filament?.temp ?? 220
  const own = filament ? (measured.find((m) => m.id === filament.id) ?? null) : null
  const canStart = status.supported && !printing && !running && filament != null
  const start = async (kind: MeasureKind) => {
    if (!filament) return
    const command = await confirmedMove(
      confirm({ title: t('tune.filament.confirm_title', { name: filament.name }), body: t(CONFIRMS[kind], { temp }), confirm: t('tune.filament.measure') }),
      measureCommand(kind, temp),
      // It homes X and Y itself, and Z stays where it is.
      false,
    )
    if (command) send(command)
  }
  const panel = (kind: MeasureKind) => ({ kind, status, own: own?.[kind] ?? null, disabled: busy, onStart: canStart ? () => start(kind) : null })
  return (
    <div className="grid gap-3.5">
      <Hero status={status} temp={temp} max={max} onTemp={canStart ? (next) => setChosen({ id: filament.id, temp: next }) : null} />
      {status.problem && !running && <Notice tone="warn">{status.problem}</Notice>}
      {status.supported && printing && filament && !(own?.advance && own.flow) && <Notice tone="info">{t('tune.full.block_printing')}</Notice>}
      {(filament || running) && (
        <div className="grid items-stretch gap-3.5 lg:grid-cols-2">
          <Panel
            {...panel('advance')}
            pill={
              own?.advance && !running &&
              (using != null ? (
                <span className="pill pill-sm tone-accent"><Check size={13} /> {t('tune.filament.in_use')}</span>
              ) : (
                <span className="pill pill-sm border border-line text-ink-2"><FileText size={13} /> {t('tune.filament.off')}</span>
              ))
            }
          >
            {own?.advance ? (
              <>
                {/* A measurement turns the curve off for its own extrusions, which says nothing about prints. */}
                {!running && (<span className={using != null ? 'text-[15px] font-semibold text-accent-ink' : 'text-[15px] text-ink-2'}>{using != null ? t('control.extruder.curve_ignores_file') : t('tune.filament.uses_file')}</span>)}
                <CurveChart curve={own.advance.curve} pa={pa} edited={own.advance.edited} />
                <Tiles curve={own.advance.curve} />
              </>
            ) : (
              <Unmeasured kind="advance" />
            )}
          </Panel>
          <Panel {...panel('flow')} pill={null}>
            {own?.flow ? (
              <>
                <div className="flex items-baseline gap-2">
                  <span className="text-[48px] leading-none font-bold tracking-tight">{own.flow.least && '≥ '}{own.flow.flow}</span>
                  <span className="text-[17px] font-semibold text-ink-3">mm³/s</span>
                </div>
                {own.flow.steps.length > 0 && <ForceChart steps={own.flow.steps} held={own.flow.held} columns />}
                <span className="text-ink-2">{t(own.flow.least ? 'tune.filament.flow_least' : 'tune.filament.flow_held')}</span>
              </>
            ) : (
              <Unmeasured kind="flow" />
            )}
          </Panel>
        </div>
      )}
      <MeasuredList all={all} busy={busy || running} />
    </div>
  )
}
