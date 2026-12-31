import { useMemo, useState } from 'react'
import { ChevronLeft, ChevronRight, Columns3, Download, Ellipsis, FileDown, History as HistoryIcon, Trash2 } from 'lucide-react'
import { Card, Choices, Dialog, Empty, Loading, MenuButton, SortHeader, Spinner, Toggle, confirm, SearchField } from '../ui'
import { attempt, toast } from '../toast'
import { FLUIDD, useDbItem } from '../../state/database'
import { deleteAllJobs, history, loadHistory, useHistoryState } from '../../state/history'
import { printerHost } from '../../state/peers'
import { displayName, fmtDateTime, fmtLength } from '../../lib/format'
import { saveBlob, useWide } from '../../lib/browser'
import { csvHeader, exportValue, filterJobs, fmtSpan, groupLabel, historyColumns, isVisible, mergeColumns, sortJobs, statusGroup, STATUS_GROUPS, toggleColumn, type Column, type ConfiguredColumn, type StatusGroup } from './logic'
import { toCsv } from './csv'
import { Cell, Thumb, askDeleteJob } from './bits'
import { StatusPill, TableScroll } from '../files/cells'
import { JobDialog } from './JobDialog'
import { t } from '../../i18n'

const PAGE = 25

/** Fluidd's History card: the job table with its columns, search, Load all, Remove all, and CSV export. */
export function JobsCard() {
  const jobs = useHistoryState((s) => s.jobs)
  const loaded = useHistoryState((s) => s.loaded)
  const loading = useHistoryState((s) => s.loading)
  const allLoaded = useHistoryState((s) => s.allLoaded)
  const [configured, saveConfigured] = useDbItem<ConfiguredColumn[] | null>(FLUIDD, 'uiSettings.tableHeaders.history', null)
  const [query, setQuery] = useState('')
  const [group, setGroup] = useState<StatusGroup | 'all'>('all')
  const [sort, setSort] = useState<{ key: string; desc: boolean }>({ key: 'start_time', desc: true })
  const [page, setPage] = useState(0)
  const [open, setOpen] = useState<string | null>(null)
  const [picker, setPicker] = useState(false)
  const [exporting, setExporting] = useState(false)

  const allColumns = useMemo(() => mergeColumns(historyColumns(jobs), configured), [jobs, configured])
  const columns = allColumns.filter(isVisible)
  const counts = useMemo(() => {
    const c: Record<string, number> = { all: jobs.length }
    for (const j of jobs) c[statusGroup(j.status)] = (c[statusGroup(j.status)] ?? 0) + 1
    return c
  }, [jobs])
  const list = useMemo(() => sortJobs(filterJobs(jobs, query, group), sort.key, sort.desc), [jobs, query, group, sort])
  // One layout at a time, the table on wider screens and the list on phones.
  const wide = useWide()
  const pages = Math.max(1, Math.ceil(list.length / PAGE))
  const p = Math.min(page, pages - 1)
  const rows = list.slice(p * PAGE, p * PAGE + PAGE)
  const openJob = jobs.find((j) => j.job_id === open) ?? null

  const sortBy = (key: string) => (setSort((s) => (s.key === key ? { key, desc: !s.desc } : { key, desc: key !== 'filename' })), setPage(0))

  const removeAll = async () => {
    if (await confirm({ title: t('history.jobs.remove_all_title'), body: t('history.jobs.remove_all_body'), confirm: t('history.jobs.remove_all'), danger: true })) attempt(deleteAllJobs)
  }

  const exportCsv = async () => {
    setExporting(true)
    try {
      let all = jobs
      if (!allLoaded) {
        await loadHistory(0)
        all = history.get().jobs
      }
      // The headers stay in English: the file is read by spreadsheets and scripts.
      const cols = [{ key: 'filename', label: '', message: 'common.name' as const }, ...mergeColumns(historyColumns(all), configured).filter(isVisible)]
      const csv = toCsv([cols.map(csvHeader), ...all.map((j) => cols.map((c) => exportValue(j, c.key)))])
      // The BOM makes Excel read the file as UTF-8.
      saveBlob(new Blob(['﻿', csv], { type: 'text/csv;charset=utf-8' }), `print-history-${printerHost() ?? 'printer'}.csv`)
    } catch {
      toast(t('history.jobs.export_failed'), 'error')
    }
    setExporting(false)
  }

  return (
    <Card
      title={t('app.nav.history')}
      icon={<HistoryIcon size={14} />}
      aside={
        <span className="inline-flex items-center gap-1">
          {wide && (
            <button className="iconbtn" onClick={() => setPicker(true)} title={t('history.jobs.columns')} aria-label={t('history.jobs.columns')}>
              <Columns3 size={16} />
            </button>
          )}
          <button className="iconbtn" onClick={exportCsv} disabled={exporting || jobs.length === 0} title={t('history.jobs.export_csv')} aria-label={t('history.jobs.export_csv')}>
            {exporting ? <Spinner size={14} /> : <FileDown size={16} />}
          </button>
          {(!allLoaded || jobs.length > 0) && (
            <MenuButton
              button={<Ellipsis size={16} />}
              label={t('history.jobs.more')}
              items={[
                !allLoaded && { label: t('history.jobs.load_all'), icon: <Download size={15} />, onSelect: () => attempt(() => loadHistory(0)) },
                jobs.length > 0 && { label: t('history.jobs.remove_all'), icon: <Trash2 size={15} />, danger: true, onSelect: removeAll },
              ]}
            />
          )}
        </span>
      }
    >
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <SearchField className="min-w-[200px] flex-1 sm:max-w-[320px]" placeholder={t('history.jobs.search')} value={query} onChange={(v) => (setQuery(v), setPage(0))} spellCheck={false} />
        <div className="-mx-1 max-w-full overflow-x-auto px-1">
          <Choices
            value={group}
            onChange={(v) => (setGroup(v), setPage(0))}
            options={[{ value: 'all' as const, label: t('common.all') }, ...STATUS_GROUPS.map((g) => ({ value: g, label: groupLabel(g) }))].map((o) => ({
              value: o.value,
              label: (
                <>
                  {o.label}
                  <span className="text-[11.5px] font-semibold text-ink-2">{counts[o.value] ?? 0}</span>
                </>
              ),
            }))}
          />
        </div>
      </div>

      {!loaded ? (
        <Loading size={22} />
      ) : list.length === 0 ? (
        <Empty>{jobs.length === 0 ? t('history.jobs.empty') : t('history.jobs.no_match')}</Empty>
      ) : (
        <>
          {/* Phones: one row per job with the essentials; the dialog has the rest. */}
          {!wide && (
            <div className="grid grid-cols-1 gap-1.5">
              {rows.map((j) => (
                <button key={j.job_id} className={`flex items-center gap-3 rounded-xl border-0 well p-2.5 text-left text-ink ${j.exists ? '' : 'text-ink-2'}`} onClick={() => setOpen(j.job_id)}>
                  <Thumb filename={j.filename} meta={j.metadata} exists={j.exists} size={46} />
                  <span className="grid min-w-0 flex-1 gap-1">
                    <span className="line-clamp-2 font-semibold [overflow-wrap:anywhere]">{displayName(j.filename)}</span>
                    <span className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] text-ink-3">
                      <StatusPill status={j.status} />
                      <span>{fmtDateTime(j.start_time * 1000)}</span>
                      <span className="num">{fmtSpan(j.print_duration)}</span>
                      {j.filament_used > 0 && <span className="num">{fmtLength(j.filament_used)}</span>}
                    </span>
                  </span>
                </button>
              ))}
            </div>
          )}

          {/* Tablets and desktops: Fluidd's table, with the columns picked in either UI. */}
          {wide && (
            <TableScroll className="-mx-4">
              <table className="table">
                <thead>
                  <tr>
                    <th className="w-[56px] !pl-4" />
                    <SortHeader className="stick-start" label={t('common.name')} on={sort.key === 'filename'} desc={sort.desc} onSort={() => sortBy('filename')} />
                    {columns.map((c) => (
                      c.kind === 'colors' ? <th key={c.key}>{c.label}</th> : <SortHeader key={c.key} label={c.label} on={sort.key === c.key} desc={sort.desc} onSort={() => sortBy(c.key)} />
                    ))}
                    <th className="stick-end w-[44px]" />
                  </tr>
                </thead>
                <tbody>
                  {rows.map((j) => (
                    <tr key={j.job_id} className={`cursor-pointer ${j.exists ? '' : 'text-ink-2'}`} onClick={() => setOpen(j.job_id)}>
                      <td className="!py-1.5 !pl-4">
                        <Thumb filename={j.filename} meta={j.metadata} exists={j.exists} size={36} />
                      </td>
                      <td className="stick-start max-w-[240px] min-w-[180px] xl:max-w-[340px]">
                        <div className="truncate font-semibold" title={j.filename}>
                          {displayName(j.filename)}
                        </div>
                        {j.filename.includes('/') && <div className="truncate text-[11.5px] text-ink-3">{j.filename.slice(0, j.filename.lastIndexOf('/'))}</div>}
                      </td>
                      {columns.map((c) => (
                        <td key={c.key} className="whitespace-nowrap text-ink-2">
                          <Cell job={j} col={c} />
                        </td>
                      ))}
                      <td className="stick-end !pr-3" onClick={(e) => e.stopPropagation()}>
                        <MenuButton
                          button={<Ellipsis size={16} />}
                          label={t('history.jobs.job_actions')}
                          items={[
                            { label: t('history.jobs.details'), onSelect: () => setOpen(j.job_id) },
                            { label: t('common.delete'), icon: <Trash2 size={15} />, danger: true, onSelect: () => askDeleteJob(j) },
                          ]}
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </TableScroll>
          )}

          <div className="mt-3 flex flex-wrap items-center gap-2 text-[12.5px] text-ink-3">
            <span className="num">
              {t(allLoaded ? 'history.jobs.range' : 'history.jobs.range_loaded', { from: p * PAGE + 1, to: Math.min(list.length, p * PAGE + PAGE), total: list.length })}
            </span>
            {!allLoaded && (
              <button className="btn btn-sm btn-ghost" disabled={loading} onClick={() => attempt(() => loadHistory(0))} title={t('history.jobs.load_all_hint')}>
                {loading ? <Spinner size={13} /> : <Download size={14} />} {t('history.jobs.load_all')}
              </button>
            )}
            <span className="flex-1" />
            <button className="iconbtn" disabled={p === 0} onClick={() => setPage(p - 1)} aria-label={t('history.jobs.previous_page')}>
              <ChevronLeft size={17} />
            </button>
            <span className="num">{t('history.jobs.page', { page: p + 1, pages })}</span>
            <button className="iconbtn" disabled={p >= pages - 1} onClick={() => setPage(p + 1)} aria-label={t('history.jobs.next_page')}>
              <ChevronRight size={17} />
            </button>
          </div>
        </>
      )}

      {openJob && <JobDialog job={openJob} onClose={() => setOpen(null)} />}
      <ColumnsDialog open={picker} onClose={() => setPicker(false)} columns={allColumns} onToggle={(key, v) => attempt(() => saveConfigured(toggleColumn(configured, key, v)))} />
    </Card>
  )
}

function ColumnsDialog({ open, onClose, columns, onToggle }: { open: boolean; onClose: () => void; columns: Column[]; onToggle: (key: string, visible: boolean) => void }) {
  return (
    <Dialog open={open} onClose={onClose} title={t('history.jobs.columns')}>
      <div className="grid gap-x-6 sm:grid-cols-2">
        {columns.map((c) => (
          <label key={c.key} className="flex items-center justify-between gap-3 border-b border-line py-2">
            <span>{c.label}</span>
            <Toggle checked={isVisible(c)} onChange={(v) => onToggle(c.key, v)} label={c.label} />
          </label>
        ))}
      </div>
    </Dialog>
  )
}
