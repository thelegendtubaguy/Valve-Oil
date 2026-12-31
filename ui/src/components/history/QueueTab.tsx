import { Fragment, useMemo, useRef, useState, type ReactNode } from 'react'
import { ArrowDown, ArrowUp, Clock, Ellipsis, GripVertical, ListOrdered, Pencil, Plus, Trash2, Undo2, X } from 'lucide-react'
import { Card, Dialog, DialogActions, Empty, Loading, MenuButton, confirm, SearchField } from '../ui'
import { attempt } from '../toast'
import { PrintDialog } from '../PrintDialog'
import { OtherThumb, PrintHereButton, TakeFailed, TakeProgress } from '../queue/OtherPrints'
import { Copies, FilamentSpool, PlateOf, PrinterSwatch, QueueSlots, QueueThumb, timeAndGrams } from '../queue/parts'
import { printerState } from '../printers/PrinterMenu'
import { queueFiles } from '../files/queue'
import { useBusy } from '../../lib/browser'
import { qidiBoxSlotLabel, qidiColors } from '../../qidi/qidi-box'
import { useBox, type BoxState } from '../../state/box'
import { listAnd } from '../../state/box-model'
import { useFileMeta, useFiles, useFilesMeta, type FileMeta } from '../../state/files'
import { metaOfPlate } from '../../state/plates'
import { betweenPrints, usePrintSchedule } from '../../state/job'
import { otherTools, otherTypes, type OtherQueue } from '../../state/other-queues'
import { useOtherQueues } from '../../state/peers'
import { canStart, filamentName, printName, queueCommands, usePrintQueue, type AwayPrint, type QueuedPrint } from '../../state/print-queue'
import { missingText, useQueueNeeds } from '../../state/print-queue-needs'
import { PRINT_SCHEDULE_CANCEL, type PrintSchedule } from '../../state/print-schedule'
import { runGcode, useKlippyReady, usePrinter } from '../../state/printer'
import type { SlotNeed } from '../../state/spool-needs'
import { displayName, fmtDateTime, fmtDayTime, fmtDuration } from '../../lib/format'
import { movedPrint, queueTotals } from './logic'
import { Thumb } from './bits'
import { useSeen } from '../files/seen'
import { t } from '../../i18n'

const NONE: QueuedPrint[] = []
const NONE_AWAY: AwayPrint[] = []

/** This printer's queue, then what's queued on others of its model while it could print them. */
export function QueueTab() {
  const free = usePrinter((s) => betweenPrints(s.status.print_stats?.state ?? 'standby'))
  const others = useOtherQueues(free)
  return (
    <div className="grid grid-cols-1 gap-4">
      <TakeFailed />
      <TakeProgress />
      <OwnQueue />
      {others.map((queue) => (
        <OtherQueueCard key={queue.printer.id} queue={queue} />
      ))}
    </div>
  )
}

/** The prints waiting for the build plate, in the order they print: add, reorder, choose slots, and remove. */
function OwnQueue() {
  const queue = usePrintQueue()
  const entries = queue?.entries ?? NONE
  const away = queue?.away ?? NONE_AWAY
  const metas = useFilesMeta(useMemo(() => [...entries, ...away].map((e) => e.file), [entries, away]))
  const needs = useQueueNeeds(queue)
  const box = useBox()
  const ready = useKlippyReady()
  const schedule = usePrintSchedule()
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState<QueuedPrint | null>(null)
  const [busy, whileBusy] = useBusy()
  // A print being dragged, or moved until Klipper's queue changes from `sent`, the one it was moved in.
  const [move, setMove] = useState<{ id: string; to: number; sent: QueuedPrint[] | null } | null>(null)
  if (move?.sent && move.sent !== entries) setMove(null)
  const list = useRef<HTMLDivElement>(null)

  const shown = move ? movedPrint(entries, move.id, move.to) : entries

  const send = (id: string, to: number) => {
    const from = entries.findIndex((e) => e.id === id)
    if (busy || !ready || from < 0 || to < 0 || to >= entries.length || to === from) return setMove(null)
    setMove({ id, to, sent: entries })
    void whileBusy(async () => {
      if ((await attempt(() => queueCommands.move(id, to))) === undefined) setMove(null)
    })
  }
  const act = (run: () => Promise<unknown>) => {
    if (!busy) void whileBusy(() => attempt(run))
  }
  const removeAll = async () => {
    if (!(await confirm({ title: t('queue.remove_all_title'), body: t('queue.remove_all_body'), confirm: t('queue.remove_all'), danger: true }))) return
    act(async () => {
      // The last first, so the next print stays next if this stops partway.
      for (const e of [...entries].reverse()) await queueCommands.remove(e.id)
    })
  }

  const dragging = move && !move.sent
  const movable = entries.length > 1
  const totals = queueTotals(entries, metas)
  // A copy another printer is taking keeps its place, after the last entry too.
  const awayAt = (place: number) =>
    away
      .filter((a) => (place < entries.length ? a.place === place : a.place >= place))
      .map((a) => (
        <Row key={a.take} file={a.file} plate={a.plate} thumb={<QueueThumb file={a.file} meta={metaOfPlate(metas[a.file], a.plate)} size={44} />} handle={movable && <NoHandle />} place="" line={<span className="text-accent-ink">{t('queue.other.going', { name: a.name })}</span>}>
          <button className="btn btn-sm flex-none" disabled={!ready || busy} onClick={() => act(() => queueCommands.takeBack(a.take))}>
            <Undo2 size={13} /> {t('queue.other.take_back')}
          </button>
        </Row>
      ))
  return (
    <Card
      title={t('queue.title')}
      icon={<ListOrdered size={14} />}
      asideClassName="num text-[12.5px] font-medium"
      aside={
        <>
          {entries.length > 0 && <span className="max-sm:hidden">{[t('queue.prints', { count: totals.prints }), ...(totals.seconds ? [fmtDuration(totals.seconds)] : [])].join(' · ')}</span>}
          <button className="btn btn-sm ml-3" disabled={!ready} onClick={() => setAdding(true)}>
            <Plus size={14} /> {t('queue.add_files')}
          </button>
        </>
      }
    >
      {!entries.length && !away.length && !schedule ? (
        <Empty>{t('queue.empty')}</Empty>
      ) : (
        <div className="grid grid-cols-1 gap-1.5">
          <div
            ref={list}
            className="grid grid-cols-1 gap-1.5 empty:hidden"
            onPointerMove={(e) => {
              if (!dragging || !e.currentTarget.hasPointerCapture(e.pointerId)) return
              const rows = Array.from(e.currentTarget.querySelectorAll('[data-queued]'))
              const at = rows.findIndex((row) => row.getBoundingClientRect().bottom >= e.clientY)
              const to = at < 0 ? rows.length - 1 : at
              if (to !== move.to) setMove({ ...move, to })
            }}
            onPointerUp={() => dragging && send(move.id, move.to)}
            onPointerCancel={() => dragging && setMove(null)}
            onLostPointerCapture={() => setMove((m) => (m?.sent ? m : null))}
          >
            {shown.map((e, i) => (
              <Fragment key={e.id}>
                {awayAt(i)}
                <Row
                  queued
                  file={e.file}
                  plate={e.plate}
                  copies={e.copies}
                  thumb={<QueueThumb file={e.file} meta={metaOfPlate(metas[e.file], e.plate)} size={44} />}
                  lifted={dragging && move.id === e.id}
                  handle={
                    movable && (
                      <button
                        type="button"
                        className="-m-2 flex-none cursor-grab touch-none border-0 bg-transparent p-2 text-ink-3 select-none max-sm:hidden"
                        aria-label={t('queue.move', { name: printName(e) })}
                        aria-keyshortcuts="ArrowUp ArrowDown"
                        onKeyDown={(event) => {
                          if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return
                          event.preventDefault()
                          if (!busy) send(e.id, i + (event.key === 'ArrowUp' ? -1 : 1))
                        }}
                        onPointerDown={(event) => {
                          if (!event.isPrimary || event.button !== 0 || busy || !ready) return
                          // Captured on the list, since reordering can detach the handle and lose the drag.
                          list.current?.setPointerCapture(event.pointerId)
                          setMove({ id: e.id, to: i, sent: null })
                        }}
                      >
                        <GripVertical size={16} />
                      </button>
                    )
                  }
                  place={i + 1}
                  line={<EntryLine entry={e} meta={metaOfPlate(metas[e.file], e.plate)} short={needs.entries[e.id]?.short ?? []} box={box} />}
                  wraps={!canStart(e)}
                  slots={<QueueSlots entry={e} names />}
                >
                  <MenuButton
                    button={<Ellipsis size={16} />}
                    label={t('queue.actions', { name: printName(e) })}
                    items={[
                      // Without a Box the same dialog still changes the copies and the mesh.
                      e.problem !== 'file_missing' && { label: box.boxCount > 0 ? t('queue.missing.choose_slots') : t('common.edit'), icon: <Pencil size={15} />, disabled: !ready, onSelect: () => setEditing(e) },
                      i > 0 && { label: t('queue.move_up'), icon: <ArrowUp size={15} />, disabled: !ready || busy, onSelect: () => send(e.id, i - 1) },
                      i < shown.length - 1 && { label: t('queue.move_down'), icon: <ArrowDown size={15} />, disabled: !ready || busy, onSelect: () => send(e.id, i + 1) },
                      { label: t('common.remove'), icon: <Trash2 size={15} />, danger: true, disabled: !ready || busy, onSelect: () => act(() => queueCommands.remove(e.id)) },
                    ]}
                  />
                </Row>
              </Fragment>
            ))}
            {awayAt(entries.length)}
          </div>
          {schedule && <ScheduledRow schedule={schedule} indent={movable} />}
        </div>
      )}

      {movable && (
        <div className="mt-3 flex justify-end">
          <button className="btn btn-sm btn-ghost" disabled={!ready || busy} onClick={removeAll}>
            <Trash2 size={14} /> {t('queue.remove_all')}
          </button>
        </div>
      )}

      {adding && <AddFilesDialog onClose={() => setAdding(false)} />}
      {editing && <PrintDialog filename={editing.file} entry={editing} onClose={() => setEditing(null)} />}
    </Card>
  )
}

const NoHandle = () => <span className="w-4 flex-none max-sm:hidden" />

/** A print in a queue. `queued` marks one that dragging counts among the places. */
function Row({ file, plate = null, copies = 1, thumb, handle, place, queued, line, wraps, slots, lifted, children }: { file: string; plate?: number | null; copies?: number; thumb: ReactNode; handle?: ReactNode; place?: ReactNode; queued?: boolean; line: ReactNode; wraps?: boolean; slots?: ReactNode; lifted?: boolean | null; children: ReactNode }) {
  return (
    <div data-queued={queued} className={`well flex items-center gap-3 rounded-xl p-2 pr-3 ${lifted ? 'shadow-[inset_0_0_0_2px_var(--accent)]!' : ''}`}>
      {handle}
      {place != null && <span className="num grid w-4 flex-none place-items-center text-[12px] font-bold text-ink-3">{place}</span>}
      {thumb}
      <div className="min-w-0 flex-1">
        <div className="flex font-semibold" title={file}>
          <span className="truncate">{displayName(file)}</span>
          <PlateOf n={plate} />
          <Copies n={copies} />
        </div>
        {/* Why a print can't start is read whole. */}
        <div className={`num text-[12.5px] text-ink-3 ${wraps ? '' : 'truncate'}`}>{line}</div>
      </div>
      {slots && <div className="max-w-1/2 max-sm:hidden">{slots}</div>}
      {children}
    </div>
  )
}

/** One copy's time and grams, and what keeps the print from starting, or else the spools that may run out. */
function EntryLine({ entry, meta, short, box }: { entry: QueuedPrint; meta: FileMeta | null | undefined; short: SlotNeed[]; box: BoxState }) {
  const warning = entry.problem
    ? t(`queue.problem.${entry.problem}`)
    : entry.missing.length
      ? entry.missing.map((tool) => missingText(entry, tool, box)).join(' ')
      : short.length
        ? t('queue.short.row', { slot: listAnd(short.map((s) => qidiBoxSlotLabel(s.slot))) })
        : null
  const facts = timeAndGrams(meta).join(' · ')
  return (
    <>
      {facts}
      {warning && facts && ' · '}
      {warning && (
        <span className="text-warn" title={warning}>
          {warning}
        </span>
      )}
    </>
  )
}

/** What waits on another printer, with Print here. */
function OtherQueueCard({ queue: { printer, prints } }: { queue: OtherQueue }) {
  return (
    <Card title={<span className="min-w-0 truncate">{printer.name}</span>} icon={<PrinterSwatch printer={printer} />} asideClassName="num text-[12.5px] font-medium" aside={printerState(printer)}>
      <div className="grid grid-cols-1 gap-1.5">
        {prints.map((print) => (
          <Row
            key={print.id}
            file={print.file}
            plate={print.plate}
            copies={print.copies}
            thumb={<OtherThumb printer={printer} print={print} />}
            line={
              <>
                {timeAndGrams(print.meta).join(' · ')}
                {/* The filaments' names need more room than a phone has. */}
                <span className="sm:hidden">{otherTypes(print).map((type) => ` · ${type}`)}</span>
              </>
            }
            slots={
              <span className="flex flex-wrap gap-x-3 gap-y-1">
                {otherTools(print).tools.map(({ tool, type, color }) => (
                  <FilamentSpool key={tool} colors={print.filaments[tool]?.colors.length ? print.filaments[tool].colors : qidiColors(color)} name={filamentName(print.filaments[tool]) || type} />
                ))}
              </span>
            }
          >
            <PrintHereButton printer={printer} print={print} />
          </Row>
        ))}
      </div>
    </Card>
  )
}

/** The scheduled print, which starts by itself at its time, or joins the queue then once another print has started. */
function ScheduledRow({ schedule, indent }: { schedule: PrintSchedule; indent: boolean }) {
  const meta = useFileMeta(schedule.file)
  const ready = useKlippyReady()
  const [busy, whileBusy] = useBusy()
  const time = fmtDayTime(schedule.at)
  const line = schedule.joinsQueue ? t('queue.scheduled', { time }) : t('home.schedule.starts', { time })
  return (
    <Row
      file={schedule.file}
      thumb={<QueueThumb file={schedule.file} meta={meta} size={44} />}
      handle={indent && <NoHandle />}
      place={<Clock size={14} />}
      line={<span title={line}>{line}</span>}
    >
      <button className="iconbtn" disabled={!ready || busy} title={t('home.schedule.cancel')} aria-label={t('home.schedule.cancel')} onClick={() => void whileBusy(() => attempt(() => runGcode(PRINT_SCHEDULE_CANCEL)))}>
        <X size={16} />
      </button>
    </Row>
  )
}

/** Picks G-code files from the gcodes folder to add to the queue, in the order they're ticked. */
function AddFilesDialog({ onClose }: { onClose: () => void }) {
  const files = useFiles()
  const [query, setQuery] = useState('')
  const [picked, setPicked] = useState<string[]>([])
  const list = useMemo(() => {
    const q = query.trim().toLowerCase()
    return (files ?? []).filter((f) => !q || f.path.toLowerCase().includes(q)).sort((a, b) => b.modified - a.modified)
  }, [files, query])
  const toggle = (p: string) => setPicked((s) => (s.includes(p) ? s.filter((x) => x !== p) : [...s, p]))
  // Closed first, so a second press adds nothing twice.
  const add = () => {
    onClose()
    void attempt(() => queueFiles(picked))
  }
  return (
    <Dialog
      open
      onClose={onClose}
      size="wide"
      title={t('history.queue.add_title')}
      footer={
        <DialogActions
          onCancel={onClose}
          onConfirm={add}
          disabled={!picked.length}
          label={
            <>
              <Plus size={15} /> {picked.length ? t('history.queue.add_n', { n: picked.length }) : t('queue.add')}
            </>
          }
        />
      }
    >
      <SearchField className="mb-3 block" placeholder={t('history.queue.search_files')} aria-label={t('history.queue.search_files')} value={query} onChange={setQuery} autoFocus />
      {!files ? (
        <Loading className="py-8" />
      ) : list.length === 0 ? (
        <Empty>{query ? t('history.queue.no_files_match') : t('history.queue.no_files')}</Empty>
      ) : (
        <div className="grid max-h-[52dvh] grid-cols-1 gap-1 overflow-auto">
          {list.map((f) => {
            const n = picked.indexOf(f.path)
            return (
              <button key={f.path} className={`flex items-center gap-3 rounded-lg border-0 px-2.5 py-2 text-left text-ink ${n >= 0 ? 'bg-accent-tint' : 'bg-transparent hover:bg-hover'}`} onClick={() => toggle(f.path)}>
                <span className={`num grid h-5 w-5 flex-none place-items-center rounded-md text-[11px] font-bold ${n >= 0 ? 'bg-accent text-on-accent' : ''}`} style={n >= 0 ? undefined : { boxShadow: 'inset 0 0 0 1.5px var(--line-strong)' }}>
                  {n >= 0 ? n + 1 : ''}
                </span>
                <FileThumb path={f.path} />
                <span className="line-clamp-2 min-w-0 flex-1 font-semibold [overflow-wrap:anywhere]">{displayName(f.path)}</span>
                <span className="hidden flex-none text-[12px] text-ink-3 sm:inline">{fmtDateTime(f.modified * 1000)}</span>
              </button>
            )
          })}
        </div>
      )}
    </Dialog>
  )
}

/** A file's thumbnail, once its row scrolls into view, as the list can hold every file in the library. */
function FileThumb({ path }: { path: string }) {
  const [ref, visible] = useSeen<HTMLSpanElement>()
  const meta = useFileMeta(visible ? path : null)
  return (
    <span ref={ref} className="flex-none">
      <Thumb filename={path} meta={meta ?? null} size={32} />
    </span>
  )
}
