import { useState } from 'react'
import { ListPlus, Play, Trash2 } from 'lucide-react'
import { Dialog, SectionLabel, KV } from '../ui'
import { attempt } from '../toast'
import { PrintDialog } from '../PrintDialog'
import { queueFiles } from '../files/queue'
import { usePrintQueue } from '../../state/print-queue'
import { useBusy } from '../../lib/browser'
import { useJobActive } from '../../state/job'
import { displayName, fmtDateTime, fmtLength } from '../../lib/format'
import { useFileMeta, useGcodesFile } from '../../state/files'
import { t } from '../../i18n'
import { cellText, columnColors, fmtSpan, historyColumns, type Column, type Job } from './logic'
import { Cell, Thumb, askDeleteJob } from './bits'
import { StatusPill } from '../files/cells'

// Shown in the summary at the top, so left out of the file details below.
const SUMMARY = new Set(['status', 'start_time', 'end_time', 'print_duration', 'total_duration', 'filament_used'])

/** One job: what happened, the file's slicer data, auxiliary data, and Print again, Add to queue, and Delete. */
export function JobDialog({ job, onClose }: { job: Job; onClose: () => void }) {
  const [print, setPrint] = useState(false)
  const hasQueue = usePrintQueue() != null
  const [adding, whileAdding] = useBusy()
  const printing = useJobActive()
  const hasValue = (c: Column) => (c.kind !== 'colors' ? cellText(job, c) != null : columnColors(job, c) != null)
  const details = historyColumns([job]).filter((c) => !SUMMARY.has(c.key) && c.key !== 'user' && !c.key.startsWith('auxiliary_data.') && hasValue(c))
  const aux = job.auxiliary_data ?? []
  // A print QIDI's power-loss resume restarted names QIDI's copy of the file; print and queue the original instead.
  const file = useGcodesFile(job.filename)
  const resumed = !!file && file !== job.filename
  const printable = resumed || (!!file && !!job.exists)
  const fileMeta = useFileMeta(resumed ? file : null)

  const enqueue = () => whileAdding(() => attempt(() => queueFiles([file!])))

  if (print && file) return <PrintDialog filename={file} onClose={() => (setPrint(false), onClose())} />

  return (
    <Dialog
      open
      onClose={onClose}
      size="wide"
      title={
        <span className="flex min-w-0 items-center gap-2.5">
          <span className="truncate">{displayName(job.filename)}</span>
          <StatusPill status={job.status} />
        </span>
      }
      footer={
        <>
          <button className="btn btn-danger mr-auto" onClick={() => askDeleteJob(job).then(onClose)} aria-label={t('common.delete')} title={t('common.delete')}>
            <Trash2 size={15} /> <span className="max-sm:hidden">{t('common.delete')}</span>
          </button>
          {hasQueue && printable && (
            <button className="btn max-sm:flex-1" disabled={adding} onClick={enqueue}>
              <ListPlus size={15} /> {t('queue.add')}
            </button>
          )}
          {printable && (
            <button className="btn btn-primary max-sm:flex-1" disabled={printing} onClick={() => setPrint(true)} title={printing ? t('history.job.printer_busy') : undefined}>
              <Play size={15} /> {t('home.job.print_again')}
            </button>
          )}
        </>
      }
    >
      <div className="grid gap-4 sm:grid-cols-[180px_minmax(0,1fr)]">
        <Thumb filename={resumed ? file : job.filename} meta={resumed ? fileMeta : job.metadata} exists={resumed || job.exists} size={180} className="mx-auto max-w-full sm:mx-0" />
        <div className="min-w-0">
          <div className="mb-2 text-[12.5px] break-all text-ink-3">
            {job.filename}
            {!job.exists && <span className="chip ml-2">{t('history.job.file_deleted')}</span>}
          </div>
          <div className="grid grid-cols-2 gap-2 lg:grid-cols-3">
            <Fact label={t('history.columns.start_time')} value={fmtDateTime(job.start_time * 1000)} />
            <Fact label={t('history.columns.end_time')} value={job.end_time ? fmtDateTime(job.end_time * 1000) : '—'} />
            <Fact label={t('history.columns.filament_used')} value={job.filament_used > 0 ? fmtLength(job.filament_used) : '—'} />
            <Fact label={t('history.columns.print_duration')} value={fmtSpan(job.print_duration)} />
            <Fact label={t('history.columns.total_duration')} value={fmtSpan(job.total_duration)} />
            {job.user && job.user !== '_TRUSTED_USER_' && <Fact label={t('history.columns.user')} value={job.user} />}
          </div>
        </div>
      </div>

      {details.length > 0 && (
        <>
          <SectionLabel className="mt-5 mb-1">{t('history.job.file')}</SectionLabel>
          <div className="rows-2 max-sm:!grid-cols-1">
            {details.map((c) => (
              <KV key={c.key} k={c.label}>
                <Cell job={job} col={c} />
              </KV>
            ))}
          </div>
        </>
      )}

      {aux.length > 0 && (
        <>
          <SectionLabel className="mt-5 mb-1">{t('history.job.auxiliary_data')}</SectionLabel>
          <div className="rows-2 max-sm:!grid-cols-1">
            {historyColumns([job])
              .filter((c) => c.key.startsWith('auxiliary_data.'))
              .map((c) => {
                const text = cellText(job, c)
                const a = aux.find((x) => x.name === c.key.slice(15))
                return (
                  <KV key={c.key} k={c.label} title={a?.provider}>
                    {text == null ? '—' : Array.isArray(text) ? text.join(', ') : text}
                  </KV>
                )
              })}
          </div>
        </>
      )}
    </Dialog>
  )
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="tile !gap-1 !px-3 !py-2.5">
      <span className="section-label !text-[10px]">{label}</span>
      <span className="num text-[14px] font-semibold">{value}</span>
    </div>
  )
}
