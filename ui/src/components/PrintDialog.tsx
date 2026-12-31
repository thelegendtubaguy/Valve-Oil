import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { CalendarClock, Clock, Layers, ListPlus, Play, Trash2 } from 'lucide-react'
import { Dialog, HoldButton, Notice, Segmented, Toggle } from './ui'
import { attempt, toast } from './toast'
import { hotendName, otherNozzle } from './tune/hotend'
import { HotendDialog, useHotends } from './tune/HotendChoice'
import { useMeasuredHere } from './tune/use-measured'
import { DrawnSlotSpool } from './spoolman/DrawnSlotSpool'
import { PrinterSwatch, QueueWarning } from './queue/parts'
import { boxLeftOn, completeMeta, queueSlots } from './files/queue'
import { client, runGcode, usePrinter } from '../state/printer'
import { PRINT_CHOICE_CLEAR, polarCoolerOffered, printChoiceCommand, printChoiceDefaults, type PrintChoice } from '../state/print-choice'
import { deleteItem, fetchMeta, thumbnailUrl, type FileMeta } from '../state/files'
import { metaOfPlate, metaOfPlates, plateCount } from '../state/plates'
import { useBox, QIDI_BOX_EXTERNAL_SLOT } from '../state/box'
import { chooseSource, externalChosen, sourceCommands, sourceSlots, sourcesOk, type PrintSources } from '../state/print-sources'
import { MAX_COPIES, printName, queueChoice, queueCommands, usePrintQueue, type PrintQueue, type QueuedPrint } from '../state/print-queue'
import { shortText, useQueueNeeds, type DraftPrint } from '../state/print-queue-needs'
import { matchOtherSlots, otherSlots, otherTools, type OtherPrint } from '../state/other-queues'
import { otherPicture, takePrint } from '../state/peers'
import type { PairedPrinter } from '../state/peers-model'
import { PRINT_SCHEDULE_OBJECT, dateInputValue, defaultScheduleAt, printScheduleCommand, scheduleAt, scheduleAtOk, scheduleDateRange, timeInputValue } from '../state/print-schedule'
import { matchQidiBoxSlots, qidiBoxFileTools, qidiBoxSlotsForTool, normalizeQidiColor, qidiTextColor, type QidiBoxSlot, type QidiBoxTool } from '../qidi/qidi-box'
import { boxMetadata } from '../state/file-tools'
import { displayName, fmtSize, fmtDuration, fmtAgo, fmtDayTime } from '../lib/format'
import { useBusy, useTicking } from '../lib/browser'
import { useBedDryHome, useJobActive, usePrintSchedule } from '../state/job'
import { t } from '../i18n'
import { isRecord } from '../lib/json'

const NO_VARIABLES: Record<string, unknown> = {}

type When = 'now' | 'later' | 'queue'

/**
 * The slots a queued print's dialog opens with, none for a filament that isn't loaded any more. A file uploaded again
 * may use other filaments, and a print queued with the Box off has no slots, so both are matched as a new print is.
 */
function entrySources(entry: QueuedPrint, tools: QidiBoxTool[], slots: QidiBoxSlot[]): PrintSources {
  if (entry.problem === 'file_changed' || !Object.keys(entry.slots).length) return matchQidiBoxSlots(tools, slots)
  return Object.fromEntries(tools.map(({ tool }) => [tool, entry.missing.includes(tool) ? null : (entry.slots[tool] ?? null)]))
}

/**
 * File details and Start print. With a QIDI Box connected and on, each filament in the file is matched to a loaded slot
 * first, or the external spool prints every filament for this print. With the Box off, every filament prints from the
 * external spool. Later schedules the print, with the same choices, for a date and time up to 7 days ahead. Queue adds
 * it to the queue, which is all that's offered while a print runs. With `entry` it changes that queued print. With
 * `other` it prints one queued on a paired printer here, whose file comes over once the plate is confirmed.
 *
 * A file with several plates prints as all of them: the first starts and the others go in the queue, or all are queued.
 * With `plate`, as for printing the last one again, it's that plate alone.
 */
export function PrintDialog({ filename, plate = null, entry, other, onClose }: { filename: string; plate?: number | null; entry?: QueuedPrint; other?: { printer: PairedPrinter; print: OtherPrint }; onClose: () => void }) {
  const [fileMeta, setMeta] = useState<FileMeta | null>(other?.print.meta ?? null)
  const onePlate = entry || other || plate != null
  const plateIndex = entry ? entry.plate : plate
  const meta = useMemo(() => (onePlate ? metaOfPlate(fileMeta, plateIndex) : metaOfPlates(fileMeta)), [fileMeta, onePlate, plateIndex])
  const plates = onePlate ? 1 : plateCount(fileMeta)
  const box = useBox()
  // Whether a print runs, and its file, rather than the whole job, whose numbers change with every status.
  const busy = useJobActive()
  // Klipper refuses print starts while filament dries on the bed.
  const { printStart } = useBedDryHome()
  const jobFile = usePrinter((s) => (s.status.print_stats?.filename ?? '') as string)
  const hasBox = box.boxCount > 0
  const [mapping, setMapping] = useState<PrintSources>({})
  const [starting, whileStarting] = useBusy()
  const variables = usePrinter((s) => {
    const v = s.status.save_variables?.variables
    return isRecord(v) ? v : NO_VARIABLES
  })
  const objects = usePrinter((s) => s.objects)
  const profiles = usePrinter((s) => Object.keys(s.status.bed_mesh?.profiles ?? {}))
  const offered = polarCoolerOffered(objects, variables)
  const defaults = printChoiceDefaults(variables, offered)
  // The operator's changes; anything not changed follows the printer's settings as they are when the print starts.
  const [changes, setChanges] = useState<Partial<PrintChoice>>({
    ...(entry?.mesh != null && { mesh: entry.mesh }),
    ...(entry?.polarCooler != null && { polarCooler: entry.polarCooler }),
  })
  const chosen: PrintChoice = { ...defaults, ...changes, ...(!offered && { polarCooler: null }) }
  const queue = usePrintQueue()
  const canStart = printStart && !busy
  // Later is offered where Start is, on a printer with vo_print_schedule, and not while a print runs or is paused.
  const scheduleOffered = usePrinter((s) => s.objects.includes(PRINT_SCHEDULE_OBJECT)) && canStart && !entry && !other && plate == null
  const [when, setWhen] = useState<When>('now')
  // The queue stays chosen once a print runs, so Add to queue doesn't turn into Start print as that print ends.
  if (queue && !entry && !other && !canStart && !starting && when !== 'queue') setWhen('queue')
  const [day, setDay] = useState('')
  const [time, setTime] = useState('')
  const later = scheduleOffered && when === 'later'
  const queued = !!entry || when === 'queue'
  // Copies left as they are follow the queue, where another start may take one.
  const listed = entry && queue?.entries.find((e) => e.id === entry.id)
  const [typedCopies, setTypedCopies] = useState<string | null>(null)
  const copiesText = typedCopies ?? String((listed ?? entry)?.copies ?? 1)
  const copiesOffered = !!queue && !later && !other
  const typedOk = /^\d+$/.test(copiesText) && Number(copiesText) >= 1 && Number(copiesText) <= MAX_COPIES
  const copies = copiesOffered && typedOk ? Number(copiesText) : 1
  const copiesOk = !copiesOffered || typedOk
  // Started, or removed on the other UI, so there is nothing left to change.
  const gone = !!entry && !!queue && !listed
  useEffect(() => {
    if (gone) onClose()
  }, [gone, onClose])
  const scheduled = usePrintSchedule()
  // A time that passes while the dialog is open turns Schedule off.
  useTicking(later, 15_000)
  const atMs = later ? scheduleAt(day, time) : null
  const nowMs = Date.now()
  const atOk = scheduleAtOk(atMs, nowMs)
  const chooseWhen = (next: When) => {
    if (next === 'later' && !day) {
      const at = defaultScheduleAt(Date.now())
      setDay(dateInputValue(at))
      setTime(timeInputValue(at))
    }
    setWhen(next)
  }

  useEffect(() => {
    if (other) return
    let live = true
    fetchMeta(filename, true).then(async (m) => {
      if (!live) return
      setMeta(m)
      const again = hasBox && m ? await completeMeta(filename, m) : null
      if (live && again) setMeta(again)
    })
    return () => {
      live = false
    }
    // Read once per file. Whether a Box is connected only decides the rescan, and a Box connecting later reads nothing again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filename])

  const otherPrint = other?.print
  const fileTools = useMemo(() => (otherPrint ? otherTools(otherPrint) : meta ? qidiBoxFileTools(boxMetadata(meta)) : null), [meta, otherPrint])
  // Match once per file, and again only when a rescan finds other tools; the user's picks win after that.
  const toolsKey = fileTools && JSON.stringify(fileTools)
  const [matchedTools, setMatchedTools] = useState<string | null>(null)
  if (toolsKey !== matchedTools) {
    setMatchedTools(toolsKey)
    if (fileTools && hasBox) setMapping(otherPrint ? matchOtherSlots(otherPrint, box.slots) : entry ? entrySources(entry, fileTools.tools, box.slots) : matchQidiBoxSlots(fileTools.tools, box.slots))
  }

  const useBoxForPrint = queued ? boxLeftOn(variables, box.enabled) : box.enabled
  const sources = { hasBox, enabled: useBoxForPrint, fileTools, sources: mapping }
  const mappingOk = sourcesOk(sources)
  // The external spool prints every filament: chosen for this print, or the Box is off.
  const external = !useBoxForPrint || (fileTools != null && externalChosen(fileTools.tools, mapping))
  const slots = useMemo(() => queueSlots({ hasBox, enabled: useBoxForPrint, fileTools, sources: mapping }), [hasBox, useBoxForPrint, fileTools, mapping])
  const entryId = entry?.id
  const draft = useMemo<DraftPrint>(() => ({ meta, slots, copies, at: entryId ? { entry: entryId } : queued ? 'last' : 'first' }), [meta, slots, copies, entryId, queued])

  const start = () =>
    whileStarting(() =>
      attempt(async () => {
        if (copies > 1 || plate != null) {
          const { waiting } = await queueCommands.startFile(filename, { slots, copies, plate, ...queueChoice(chosen, defaults) })
          // Home shows a print that waits for the timelapse.
          if (!waiting) toast(t('app.print.started', { name: displayName(filename) }))
          location.hash = '#/home'
          return onClose()
        }
        // The Box's sources and the print's choices go in one script, which stops at the first line that fails.
        const choice = printChoiceCommand(filename, chosen, defaults)
        const lines = [...sourceCommands(sources), ...(choice ? [choice] : [])]
        if (lines.length) await runGcode(lines.join('\n'))
        try {
          await client.print('start', { filename })
        } catch (e) {
          if (choice) void runGcode(PRINT_CHOICE_CLEAR).catch(() => {})
          throw e
        }
        toast(t('app.print.started', { name: displayName(filename) }))
        location.hash = '#/home'
        onClose()
      }),
    )

  // The page it was opened from shows the copy's progress.
  const printHere = ({ printer, print }: NonNullable<typeof other>) =>
    whileStarting(() =>
      attempt(async () => {
        // Every tool needs a slot here, so without the Box that's the external spool.
        const all = Object.fromEntries((fileTools?.tools ?? []).map(({ tool }) => [tool, QIDI_BOX_EXTERNAL_SLOT]))
        await takePrint(printer.id, print, { slots: hasBox && useBoxForPrint ? Object.fromEntries(sourceSlots(sources)) : all, ...queueChoice(chosen, defaults), plate: queue?.plate ?? '' })
        onClose()
      }),
    )

  // One line, with the Box's sources and the print's choices, which the printer sends itself at the time.
  const schedule = async () => {
    if (!scheduleAtOk(atMs, Date.now())) return
    await whileStarting(() =>
      attempt(async () => {
        await runGcode(printScheduleCommand(filename, atMs, sourceSlots(sources), chosen, defaults))
        toast(t('app.print.scheduled', { file: displayName(filename), time: fmtDayTime(atMs / 1000) }))
        location.hash = '#/home'
        onClose()
      }),
    )
  }

  const add = () =>
    whileStarting(() =>
      attempt(async () => {
        await queueCommands.add(filename, { slots, copies, plate, ...queueChoice(chosen, defaults) })
        toast(t('queue.added', { name: displayName(filename) }))
        onClose()
      }),
    )

  const save = (id: string) =>
    whileStarting(() =>
      attempt(async () => {
        await queueCommands.edit(id, { slots, ...(typedCopies != null && { copies }), ...queueChoice(chosen, defaults) })
        onClose()
      }),
    )

  // The file leaves the lists at once; it comes back, with the error, if Moonraker can't delete it.
  const remove = () => {
    onClose()
    void attempt(() => deleteItem('gcodes', { kind: 'file', path: filename, modified: meta?.modified }))
  }

  const copiesRow = copiesOffered && <CopiesRow text={copiesText} ok={typedOk} rest={queued ? 0 : copies * plates - 1} onChange={setTypedCopies} />
  // While this print starts it reads as running, and the dialog stays as it was until it closes.
  const startOffered = !entry && !other && (canStart || (starting && !queued))
  const action = other ? (
    (canStart || starting) && (
      <button className="btn btn-primary max-sm:px-2.5!" disabled={!queue || !mappingOk || starting} onClick={() => printHere(other)}>
        <Play size={14} /> {t('queue.other.clear_print')}
      </button>
    )
  ) : entry ? (
    <button className="btn btn-primary max-sm:px-2.5!" disabled={!queue || !copiesOk || starting || !meta} onClick={() => save(entry.id)}>
      {t('common.save')}
    </button>
  ) : queued ? (
    <button className="btn btn-primary max-sm:px-2.5!" disabled={!queue || !copiesOk || starting || !meta} onClick={add}>
      <ListPlus size={14} /> {t('queue.add')}
    </button>
  ) : later ? (
    <button className="btn btn-primary max-sm:px-2.5!" disabled={!mappingOk || starting || !meta || !atOk} onClick={schedule}>
      <CalendarClock size={14} /> {t('app.print.schedule')}
    </button>
  ) : startOffered ? (
    <button className="btn btn-primary max-sm:px-2.5!" disabled={!mappingOk || !copiesOk || starting || !meta} onClick={start}>
      <Play size={14} /> {t('app.print.start')}
    </button>
  ) : null

  const { fitted } = useHotends()
  const { known } = useMeasuredHere()
  const [choosingHotend, setChoosingHotend] = useState(false)
  // Said so the operator can change the hotend, whose measured values the print uses. It starts either way.
  const nozzle = known ? otherNozzle(meta?.nozzle_diameter, fitted) : null

  const thumb = other ? otherPicture(other.printer.id, other.print) : thumbnailUrl(filename, meta, 200)
  return (
    <Dialog
      open
      onClose={onClose}
      size={hasBox ? 'wide' : undefined}
      title={<span className="block truncate">{plates > 1 ? `${displayName(filename)} · ${t('queue.plates', { count: plates })}` : printName({ file: filename, plate: other ? other.print.plate : plateIndex })}</span>}
      footer={
        <>
          {!entry && !other && (
            <HoldButton className="mr-auto max-sm:px-2!" onHold={remove} disabled={busy && jobFile === filename}>
              <Trash2 size={14} /> {t('app.print.hold_delete')}
            </HoldButton>
          )}
          {/* On a phone the way out is the close button above, which leaves the row to the other two. */}
          <button className={`btn ${action ? 'max-sm:hidden' : ''}`} onClick={onClose}>
            {t('common.close')}
          </button>
          {action}
        </>
      }
    >
      {/* With a Box, the file and its choices are on the left and each filament's slot on the right where there's room. */}
      <div className={`grid grid-cols-1 gap-4 ${hasBox ? 'md:grid-cols-2 md:gap-5' : ''}`}>
        <div className="min-w-0">
          <div className="flex gap-4">
            <div className="grid h-[84px] w-[104px] flex-none place-items-center overflow-hidden rounded-xl well sm:h-[120px] sm:w-[150px]">
              {thumb ? <img src={thumb} alt="" className="max-h-full max-w-full object-contain" /> : <Layers size={28} className="text-ink-3" />}
            </div>
            <div className="grid min-w-0 content-start gap-1.5">
              <div className="flex flex-wrap gap-1.5">
                {meta?.estimated_time != null && (
                  <span className="chip">
                    <Clock size={12} /> {fmtDuration(meta.estimated_time)}
                  </span>
                )}
                {meta?.layer_height != null && <span className="chip whitespace-normal">{t('app.print.layers', { n: meta.layer_height })}</span>}
                {meta?.filament_weight_total != null && <span className="chip">{t('app.units.g', { n: Math.round(meta.filament_weight_total) })}</span>}
              </div>
              {other ? (
                <div className="flex items-center gap-1.5 text-ink-3">
                  <PrinterSwatch printer={other.printer} />
                  <span className="min-w-0 wrap-anywhere">{t('queue.other.from', { name: other.printer.name })}</span>
                </div>
              ) : (
                <div className="text-ink-3">
                  {[meta?.slicer, meta?.size != null ? fmtSize(meta.size) : null, meta?.modified ? t('app.print.modified', { ago: fmtAgo(meta.modified) }) : null].filter(Boolean).join(' · ')}
                </div>
              )}
              {!printStart && !entry && <div className="text-warn">{t('app.print.drying')}</div>}
            </div>
          </div>

          {nozzle != null && fitted && (
            <Notice tone="warn" className="mt-4" action={<button type="button" className="btn btn-sm" onClick={() => setChoosingHotend(true)}>{t('tune.hotend.change')}</button>}>
              {t('tune.hotend.mismatch', { size: nozzle, name: hotendName(fitted) })}
            </Notice>
          )}
          {choosingHotend && <HotendDialog size={nozzle ?? undefined} onClose={() => setChoosingHotend(false)} />}

          {startOffered && (scheduleOffered || queue) && (
            <div className="mt-4 grid gap-2.5 rounded-xl well px-3.5 py-2.5">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                <div className="min-w-0 flex-1 font-semibold">{t('app.print.start_when')}</div>
                <Segmented
                  value={when}
                  label={t('app.print.start_when')}
                  onChange={chooseWhen}
                  options={[
                    { value: 'now', label: t('app.print.now') },
                    ...(scheduleOffered ? [{ value: 'later' as const, label: t('app.print.later') }] : []),
                    ...(queue ? [{ value: 'queue' as const, label: t('queue.title') }] : []),
                  ]}
                />
              </div>
              {copiesRow}
              {later && (
                <>
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                    <div className="min-w-0 flex-1 font-semibold">{t('app.print.date')}</div>
                    <input type="date" className="field" aria-label={t('app.print.date')} required {...scheduleDateRange(nowMs)} value={day} onChange={(e) => setDay(e.target.value)} />
                  </div>
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                    <div className="min-w-0 flex-1 font-semibold">{t('app.print.time')}</div>
                    <input type="time" className="field" aria-label={t('app.print.time')} required value={time} onChange={(e) => setTime(e.target.value)} />
                  </div>
                  {scheduled && <div className="text-[12.5px] text-ink-3">{t('app.print.replaces', { file: displayName(scheduled.file), time: fmtDayTime(scheduled.at) })}</div>}
                </>
              )}
            </div>
          )}

          <PrintOptions
            chosen={chosen}
            profiles={profiles}
            offered={offered}
            onMesh={(mesh) => setChanges((c) => ({ ...c, mesh }))}
            onPolarCooler={(polarCooler) => setChanges((c) => ({ ...c, polarCooler }))}
          >
            {!startOffered && copiesRow}
          </PrintOptions>
        </div>
        {hasBox && fileTools && (
          <div className="grid grid-cols-1 content-start gap-3">
            {!useBoxForPrint && <div className="text-ink-2">{t('app.print.box_off')}</div>}
            {useBoxForPrint && !fileTools.named && !external && <div className="text-ink-2">{t('app.print.unnamed')}</div>}
            {fileTools.tools.map((tool) => {
              const options = otherPrint ? otherSlots(tool, otherPrint, box.slots) : qidiBoxSlotsForTool(tool, box.slots)
              const color = normalizeQidiColor(tool.color)
              const pick = (slot: number) => setMapping((m) => chooseSource(fileTools.tools, box.slots, m, tool.tool, slot))
              const on = (slot: number) => mapping[tool.tool] === slot
              return (
                <div key={tool.tool} className="grid gap-2 rounded-xl px-3.5 py-2.5 shadow-[inset_0_0_0_1px_var(--line)]">
                  <div className="flex items-center gap-2.5">
                    <span className="inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-[12.5px] font-bold" style={{ background: color ?? 'var(--inset)', color: qidiTextColor(color), boxShadow: 'inset 0 0 0 1px rgb(128 128 128 / 0.4)' }}>
                      T{tool.tool} · {tool.type || '?'}
                    </span>
                    <span className="flex-1" />
                    {!useBoxForPrint && <span className="text-ink-3">{t('box.external_spool')}</span>}
                  </div>
                  {useBoxForPrint && (
                    <>
                      <div className="flex flex-wrap gap-1.5">
                        {options.map((s) => (
                          <button key={s.index} type="button" className={`choice pl-1! ${on(s.index) ? 'on' : ''}`} aria-pressed={on(s.index)} onClick={() => pick(s.index)} title={[s.vendor, s.name].filter(Boolean).join(' ')}>
                            <DrawnSlotSpool index={s.index} slot={s} size={26} label={false} />
                            {s.label}
                            <span className="font-medium text-ink-3">{s.name ?? s.type}</span>
                          </button>
                        ))}
                        <button type="button" className={`choice ${on(QIDI_BOX_EXTERNAL_SLOT) ? 'on' : ''}`} aria-pressed={on(QIDI_BOX_EXTERNAL_SLOT)} onClick={() => pick(QIDI_BOX_EXTERNAL_SLOT)}>
                          {t('box.external_spool')}
                        </button>
                      </div>
                      {!options.length && !external && <div className="text-[12.5px] text-ink-3">{tool.type ? t('app.print.none_of_type', { type: tool.type }) : t('app.print.none_matching')}</div>}
                    </>
                  )}
                </div>
              )
            })}
            {useBoxForPrint && !queued && !mappingOk && <Notice tone="warn">{t('app.print.map_all')}</Notice>}
            {external && !queued && box.toolheadFilament === false && <Notice tone="warn">{t('app.print.no_toolhead_filament')}</Notice>}
            {useBoxForPrint && !external && box.slots.every((s) => s.index === QIDI_BOX_EXTERNAL_SLOT || !s.present) && <div className="text-ink-3">{t('app.print.no_slots')}</div>}
            {queue && !later && <ShortSpools queue={queue} draft={draft} />}
          </div>
        )}
        {queue && !later && !hasBox && <ShortSpools queue={queue} draft={draft} />}
      </div>
    </Dialog>
  )
}

/** What this print is short of. It follows the running print, so it's apart from the dialog, which then draws less. */
function ShortSpools({ queue, draft }: { queue: PrintQueue; draft: DraftPrint }) {
  const { draft: needs } = useQueueNeeds(queue, draft)
  return needs?.short.map((need) => <QueueWarning key={need.slot}>{shortText(need, draft.copies)}</QueueWarning>)
}

/** How many to print. `rest` of them wait in the queue while the first prints. */
function CopiesRow({ text, ok, rest, onChange }: { text: string; ok: boolean; rest: number; onChange: (text: string) => void }) {
  return (
    <div className="flex items-center gap-3">
      <div className="min-w-0 flex-1">
        <div className="font-semibold">{t('queue.copies')}</div>
        {rest > 0 && <div className="text-[12.5px] text-ink-3">{t('queue.rest', { count: rest })}</div>}
      </div>
      <input className="field num w-[72px]" type="number" inputMode="numeric" min={1} max={MAX_COPIES} step={1} aria-label={t('queue.copies')} aria-invalid={!ok} value={text} onChange={(e) => onChange(e.target.value)} onFocus={(e) => e.target.select()} />
    </div>
  )
}

/** The bed mesh and, where one is attached, the polar cooler for this print only. */
function PrintOptions({ chosen, profiles, offered, onMesh, onPolarCooler, children }: { chosen: PrintChoice; profiles: string[]; offered: boolean; onMesh: (mesh: string) => void; onPolarCooler: (on: boolean) => void; children?: ReactNode }) {
  const names = chosen.mesh && !profiles.includes(chosen.mesh) ? [...profiles, chosen.mesh] : profiles
  return (
    <div className="mt-4 grid gap-2.5 rounded-xl well px-3.5 py-2.5">
      {children}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <div className="min-w-0 flex-1 font-semibold">{t('app.print.mesh')}</div>
        <select className="field max-w-full" aria-label={t('app.print.mesh')} value={chosen.mesh} onChange={(e) => onMesh(e.target.value)}>
          <option value="">{t('app.print.mesh_fresh')}</option>
          {names.map((name) => (
            <option key={name} value={name}>
              {profiles.includes(name) ? t('app.print.mesh_load', { name }) : t('app.print.mesh_missing', { name })}
            </option>
          ))}
        </select>
      </div>
      {offered && chosen.polarCooler != null && (
        <div className="flex items-center gap-3">
          <div className="min-w-0 flex-1 font-semibold">{t('app.print.polar_cooler')}</div>
          <Toggle checked={chosen.polarCooler} label={t('app.print.polar_cooler')} onChange={onPolarCooler} />
        </div>
      )}
      <div className="text-[12.5px] text-ink-3">{t('app.print.options_sub')}</div>
    </div>
  )
}
