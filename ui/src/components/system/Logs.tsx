import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ChevronRight, Download, FileText, RefreshCw, ScrollText } from 'lucide-react'
import { Card, Dialog, DialogActions, Empty, Loading, SearchField, Spinner, ToggleLabel } from '../ui'
import { attempt, toast } from '../toast'
import { client, usePrinter } from '../../state/printer'
import { useJobActive } from '../../state/job'
import { errorText, useBusy } from '../../lib/browser'
import { fmtAgo, fmtSize } from '../../lib/format'
import { LogButtons, RefreshButton, useLogFiles, type LogFile } from './bits'
import { hasMore, readEarlier, readNew, readTail, shownBytes, type LogTail } from './log-tail'
import { markSearch } from '../console/model'
import { onPageShown, pageHidden, useDebounced } from '../visibility'
import { VO_RUN_LOG_NAME } from '../../qidi/vo-status'
import { locale, t } from '../../i18n'

/** `installs` shows the installer's logs, which are otherwise folded into one row, newest first. */
export function Logs({ installs = false }: { installs?: boolean }) {
  const [showInstalls, setShowInstalls] = useState(installs)
  const { files, error, loading, load } = useLogFiles()
  const [viewing, setViewing] = useState<LogFile | null>(null)
  const [rollover, setRollover] = useState(false)
  const has = usePrinter((s) => s.server?.registered_directories.includes('logs') ?? true)
  useEffect(() => {
    load()
  }, [load])
  // Current logs first (klippy.log before klippy.log.2026-11-15), then by name.
  const sorted = useMemo(() => (files ?? []).filter((f) => !VO_RUN_LOG_NAME.test(f.filename)).sort((a, b) => rank(a.filename) - rank(b.filename) || a.filename.localeCompare(b.filename, undefined, { numeric: true })), [files])
  const runs = useMemo(() => (files ?? []).filter((f) => VO_RUN_LOG_NAME.test(f.filename)).sort((a, b) => b.modified - a.modified), [files])
  if (!has) return <Empty>{t('system.logs.no_folder')}</Empty>
  return (
    <div className="grid max-w-[1200px] grid-cols-1 gap-3.5">
      <Card
        title={t('system.tabs.logs')}
        icon={<ScrollText size={15} />}
        aside={
          <span className="flex items-center gap-1">
            <button className="btn btn-ghost btn-sm" onClick={() => setRollover(true)} title={t('system.logs.rollover_hint')}>
              {t('system.logs.rollover_logs')}
            </button>
            <RefreshButton onClick={load} loading={loading} />
          </span>
        }
      >
        {error ? (
          <Empty>{error}</Empty>
        ) : !files ? (
          <Loading className="p-6" />
        ) : sorted.length + runs.length === 0 ? (
          <Empty>{t('system.logs.none')}</Empty>
        ) : (
          <div className="-mx-1 overflow-x-auto">
            <table className="table">
              <thead>
                <tr>
                  <th>{t('common.name')}</th>
                  <th className="hidden w-px text-right sm:table-cell">{t('files.columns.size')}</th>
                  <th className="hidden w-px sm:table-cell">{t('files.columns.modified')}</th>
                  <th className="w-px" />
                </tr>
              </thead>
              <tbody>
                {runs.length > 0 && (
                  <tr>
                    <td colSpan={4}>
                      <button className="flex w-full items-center gap-2 border-0 bg-transparent p-0 text-left text-ink" aria-expanded={showInstalls} onClick={() => setShowInstalls(!showInstalls)}>
                        <ChevronRight size={14} className={`flex-none text-ink-3 ${showInstalls ? 'rotate-90' : ''}`} />
                        <span className="font-semibold">{t('updates.logs.title')}</span>
                        <span className="text-ink-3">{runs.length}</span>
                      </button>
                    </td>
                  </tr>
                )}
                {[...(showInstalls ? runs : []), ...sorted].map((f) => (
                  <tr key={f.filename}>
                    <td>
                      <button className="flex w-full min-w-0 items-center gap-2 border-0 bg-transparent p-0 text-left text-ink" onClick={() => setViewing(f)}>
                        <FileText size={14} className="flex-none text-ink-3" />
                        <span className={`code min-w-0 [overflow-wrap:anywhere] ${rank(f.filename) === 0 ? 'font-semibold' : ''}`}>{f.filename}</span>
                      </button>
                      <div className="mt-0.5 pl-[22px] text-[12px] text-ink-3 sm:hidden">
                        {fmtSize(f.size)} · {fmtAgo(f.modified)}
                      </div>
                    </td>
                    <td className="num hidden text-right whitespace-nowrap text-ink-2 sm:table-cell">{fmtSize(f.size)}</td>
                    <td className="hidden whitespace-nowrap text-ink-2 sm:table-cell" title={new Date(f.modified * 1000).toLocaleString(locale())}>
                      {fmtAgo(f.modified)}
                    </td>
                    <td className="text-right whitespace-nowrap">
                      <LogButtons file={f} onView={() => setViewing(f)} className="iconbtn inline-grid h-8 w-8 align-middle" />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {viewing && <LogViewer file={viewing} onClose={() => setViewing(null)} />}
      <RolloverDialog open={rollover} onClose={() => setRollover(false)} onDone={load} />
    </div>
  )
}

const rank = (name: string) => (/\.log$/.test(name) ? 0 : 1)

const CHUNK = 256 * 1024
/** Lines per block of the view; a block off screen is skipped by the browser, and one that didn't change isn't redrawn. */
const BLOCK = 200
const FOLLOW_MS = 3000

type Row = { n: number; text: string }

export function LogViewer({ file, onClose }: { file: LogFile; onClose: () => void }) {
  const [tail, setTail] = useState<LogTail | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [onlyMatches, setOnlyMatches] = useState(true)
  const [follow, setFollow] = useState(false)
  const pre = useRef<HTMLDivElement>(null)
  const atBottom = useRef(true)
  const url = client.fileUrl('logs', file.filename)
  // Bytes from the end Show more asks for; following reads only what was written since.
  const want = useRef(CHUNK)
  const current = useRef<LogTail | null>(null)
  const busy = useRef(false)
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => void (alive.current = false)
  }, [])

  // One read at a time: a poll that comes while one runs is skipped.
  const run = useCallback(async (read: (tail: LogTail | null) => Promise<LogTail>) => {
    if (busy.current) return
    busy.current = true
    setLoading(true)
    try {
      const next = await read(current.current)
      if (alive.current) {
        current.current = next
        setTail(next)
        setError(null)
      }
    } catch (e) {
      if (alive.current) setError(errorText(e))
    }
    busy.current = false
    if (alive.current) setLoading(false)
  }, [])
  const refresh = useCallback(() => run((t) => (t ? readNew(url, t, want.current) : readTail(url, file.size, want.current))), [run, url, file.size])
  useEffect(() => {
    current.current = null
    want.current = CHUNK
    void refresh()
  }, [refresh])
  // Following stops while the page is hidden and catches up when it's shown again.
  useEffect(() => {
    if (!follow) return
    const tick = () => {
      if (!pageHidden()) void refresh()
    }
    const timer = setInterval(tick, FOLLOW_MS)
    const stop = onPageShown(tick)
    return () => {
      clearInterval(timer)
      stop()
    }
  }, [follow, refresh])
  const more = () => {
    want.current = Math.max(want.current, tail ? shownBytes(tail) : 0) * 4
    void run((t) => (t ? readEarlier(url, t, want.current) : readTail(url, file.size, want.current)))
  }

  const q = useDebounced(query.trim().toLowerCase())
  const { blocks, matches } = useMemo(() => {
    const blocks: { id: number; rows: Row[] }[] = []
    let matches = 0
    if (!tail) return { blocks, matches }
    const add = (n: number, text: string) => {
      const hit = !!q && text.toLowerCase().includes(q)
      if (hit) matches++
      if (q && onlyMatches && !hit) return
      const id = Math.floor(n / BLOCK)
      const last = blocks[blocks.length - 1]
      if (last?.id === id) last.rows.push({ n, text })
      else blocks.push({ id, rows: [{ n, text }] })
    }
    tail.lines.forEach((text, i) => add(tail.base + i, text))
    if (tail.partial) add(tail.base + tail.lines.length, tail.partial)
    return { blocks, matches }
  }, [tail, q, onlyMatches])
  // Stay at the end as the log grows, unless the reader has scrolled up.
  useLayoutEffect(() => {
    const el = pre.current
    if (el && atBottom.current) el.scrollTop = el.scrollHeight
  }, [blocks])

  return (
    <Dialog
      open
      onClose={onClose}
      size="full"
      title={
        <span className="flex min-w-0 items-center gap-2">
          <FileText size={16} className="flex-none text-accent-ink" />
          <span className="code truncate">{file.filename}</span>
        </span>
      }
      footer={
        <>
          <span className="mr-auto text-[12.5px] text-ink-3">
            {tail ? (tail.first > 0 ? t('system.logs.showing_last', { shown: fmtSize(shownBytes(tail)), total: fmtSize(tail.total) }) : t('system.logs.all_shown', { total: fmtSize(tail.total) })) : ''}
          </span>
          {tail && hasMore(tail) && (
            <button className="btn btn-sm" disabled={loading} onClick={more}>
              {t('system.logs.show_more')}
            </button>
          )}
          <a className="btn btn-sm" href={url} download={file.filename}>
            <Download size={14} /> {t('common.download')}
          </a>
        </>
      }
    >
      <div className="flex h-full min-h-0 flex-col gap-3">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <SearchField className="min-w-0 flex-1 basis-56 [@media(height<30rem)]:basis-28" placeholder={t('common.search')} value={query} onChange={setQuery} aria-label={t('system.logs.search_log')} />
          {q && <span className="num text-[12.5px] text-ink-3">{t('system.logs.matching', { count: matches })}</span>}
          {q && (
            <ToggleLabel className="gap-2 text-[13px] text-ink-2" label={t('system.logs.only_matching')} checked={onlyMatches} onChange={setOnlyMatches} />
          )}
          <ToggleLabel className="gap-2 text-[13px] text-ink-2" title={t('system.logs.follow_hint')} label={t('system.logs.follow')} checked={follow} onChange={setFollow} />
          <button className="btn btn-sm" onClick={refresh} disabled={loading}>
            <RefreshCw size={14} className={loading ? 'spin' : ''} /> {t('common.refresh')}
          </button>
        </div>
        <div
          ref={pre}
          className="code well min-h-[100px] flex-1 overflow-auto rounded-xl p-3 text-[12px] leading-[1.55]"
          onScroll={(e) => {
            const el = e.currentTarget
            atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40
          }}
        >
          {error ? (
            <div className="text-bad">{error}</div>
          ) : !tail ? (
            <Spinner size={18} />
          ) : blocks.length === 0 ? (
            <div className="text-ink-3">{q ? t('system.logs.no_match') : t('system.logs.empty')}</div>
          ) : (
            blocks.map((b) => <LogBlock key={b.id} rows={b.rows} q={q} />)
          )}
        </div>
      </div>
    </Dialog>
  )
}

const ERROR_LINE = /^(!!|Traceback|.*\bERROR\b|.*\bError\b:)/

/** A block of lines, redrawn only when its lines or the search change; the browser skips laying it out off screen. */
const LogBlock = memo(
  function LogBlock({ rows, q }: { rows: Row[]; q: string }) {
    return (
      <div style={{ contentVisibility: 'auto', containIntrinsicBlockSize: `auto ${rows.length * 19}px` }}>
        {rows.map((l) => (
          <div key={l.n} className={`whitespace-pre-wrap [overflow-wrap:anywhere] ${ERROR_LINE.test(l.text) ? 'text-bad' : ''}`}>
            {q ? markSearch({ text: l.text }, q).map((s, i) => (s.mark ? <mark key={i} className="rounded-sm bg-accent-tint px-px text-accent-ink">{s.text}</mark> : s.text)) : l.text || ' '}
          </div>
        ))}
      </div>
    )
  },
  (a, b) => a.q === b.q && a.rows.length === b.rows.length && a.rows.every((r, i) => r.n === b.rows[i].n && r.text === b.rows[i].text),
)

function RolloverDialog({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: () => void }) {
  const busyPrinting = useJobActive()
  const [app, setApp] = useState<'' | 'klipper' | 'moonraker'>('')
  const [busy, whileBusy] = useBusy()
  // Opening, or a print starting or ending while it's open, sets the choice again.
  const [picked, setPicked] = useState<[boolean, boolean] | null>(null)
  if (picked?.[0] !== open || picked?.[1] !== busyPrinting) {
    setPicked([open, busyPrinting])
    if (open) setApp(busyPrinting ? 'moonraker' : '')
  }
  const go = async () => {
    const ok = await whileBusy(() => attempt(async () => (await client.call('server.logs.rollover', app ? { application: app } : {}), true)))
    if (ok) {
      toast(t('system.logs.rolled_over'))
      onClose()
      onDone()
    }
  }
  const opt = (value: typeof app, label: React.ReactNode, disabled = false) => (
    <label className={`flex items-center gap-2.5 rounded-lg px-2 py-1.5 ${disabled ? 'opacity-45' : 'hover:bg-hover'}`}>
      <input type="radio" name="rollover" checked={app === value} disabled={disabled} onChange={() => setApp(value)} className="accent-[var(--accent)]" />
      {label}
    </label>
  )
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={t('system.logs.rollover_logs')}
      footer={<DialogActions onCancel={onClose} onConfirm={go} disabled={busy} label={<>{busy && <Spinner size={14} />} {t('system.logs.rollover')}</>} />}
    >
      <p className="mt-0 text-ink-2">{busyPrinting ? t('system.logs.rollover_about_printing') : t('system.logs.rollover_about')}</p>
      <div className="grid gap-0.5">
        {opt('', t('common.all'), busyPrinting)}
        {opt(
          'klipper',
          <>
            {/* i18n-ignore: a file name */}
            Klipper <span className="code text-ink-3">(klippy.log)</span>
          </>,
          busyPrinting,
        )}
        {opt(
          'moonraker',
          <>
            {/* i18n-ignore: a file name */}
            Moonraker <span className="code text-ink-3">(moonraker.log)</span>
          </>,
        )}
      </div>
    </Dialog>
  )
}
