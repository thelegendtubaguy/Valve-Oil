import { memo, useEffect, useMemo, useRef, useState } from 'react'
import { ChevronDown, ChevronRight, Search } from 'lucide-react'
import { Empty } from '../ui'
import { toast } from '../toast'
import { client, partlySubscribed, usePrinter, type Status } from '../../state/printer'
import { collectorPath } from './collectors'
import { onPageShown, pageHidden } from '../visibility'
import './system.css'
import { t } from '../../i18n'

// Browse every Klipper object's fields as a live tree, as Fluidd's state explorer. Objects this page subscribes to
// update with the page; the rest are queried together every two seconds while open and the page is shown, except
// the ones that change only when Klipper restarts, which are queried once. Clicking a field gives its collector path.

/** Objects that change only when Klipper restarts. */
const ONCE = new Set(['configfile', 'gcode'])
const POLL_MS = 2000

export function StateExplorer({ onPick }: { onPick?: (path: string) => void }) {
  const objects = usePrinter((s) => s.objects)
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState<Set<string>>(new Set())
  const polled = usePolled(open)
  const q = query.trim().toLowerCase()
  const shown = useMemo(() => [...new Set(objects)].filter((o) => !q || o.toLowerCase().includes(q) || open.has(o)).sort((a, b) => a.localeCompare(b)), [objects, q, open])
  const toggle = (o: string) => setOpen((s) => new Set(s.has(o) ? [...s].filter((x) => x !== o) : [...s, o]))
  const pick =
    onPick ??
    ((path: string) => {
      navigator.clipboard?.writeText(path).then(
        () => toast(t('system.explorer.copied', { path })),
        () => toast(path),
      )
    })
  return (
    <div className="grid gap-3">
      <label className="relative">
        <Search size={15} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-ink-3" />
        <input className="field pl-8" placeholder={t('system.explorer.search')} value={query} onChange={(e) => setQuery(e.target.value)} aria-label={t('system.explorer.search')} />
      </label>
      <p className="m-0 text-[12.5px] text-ink-3">{onPick ? t('system.explorer.pick_hint') : t('system.explorer.copy_hint')}</p>
      {shown.length === 0 ? (
        <Empty>{objects.length ? t('system.explorer.no_match') : t('system.explorer.not_ready')}</Empty>
      ) : (
        <div className="vo-tree">
          {shown.map((o) => (
            <ObjectNode key={o} name={o} open={open.has(o)} polled={polled[o]} onToggle={() => toggle(o)} query={q} onPick={pick} />
          ))}
        </div>
      )}
    </div>
  )
}

/** The open objects this page doesn't subscribe to, read with one query each time. */
function usePolled(open: Set<string>): Record<string, Status[string]> {
  const names = usePrinter((s) => [...open].filter((o) => ONCE.has(o) || partlySubscribed(o) || s.status[o] == null).sort())
  const ready = usePrinter((s) => s.klippy === 'ready')
  const [polled, setPolled] = useState<Record<string, Status[string]>>({})
  const once = useRef(new Set<string>())
  // A Klipper restart can change the objects queried once.
  useEffect(() => {
    if (ready) once.current.clear()
  }, [ready])
  const key = names.join('\n')
  useEffect(() => {
    const list = key ? key.split('\n') : []
    // Closing one of the objects read once reads it again when it opens.
    for (const o of once.current) if (!list.includes(o)) once.current.delete(o)
    if (!list.length) return
    let stop = false
    const poll = async () => {
      const want = list.filter((o) => !(ONCE.has(o) && once.current.has(o)))
      if (!want.length || pageHidden()) return
      try {
        const r = await client.call<{ status: Status }>('printer.objects.query', { objects: Object.fromEntries(want.map((o) => [o, null])) })
        if (stop) return
        for (const o of want) if (ONCE.has(o)) once.current.add(o)
        setPolled((p) => ({ ...p, ...Object.fromEntries(want.map((o) => [o, r.status[o] ?? {}])) }))
      } catch {}
    }
    void poll()
    const timer = list.every((o) => ONCE.has(o)) ? undefined : setInterval(poll, POLL_MS)
    const shown = onPageShown(() => void poll())
    return () => {
      stop = true
      clearInterval(timer)
      shown()
    }
  }, [key, ready])
  return polled
}

function ObjectNode({ name, open, polled, onToggle, query, onPick }: { name: string; open: boolean; polled: Status[string] | undefined; onToggle: () => void; query: string; onPick: (p: string) => void }) {
  const live = usePrinter((s) => (open ? (name === 'configfile' ? { ...s.status.configfile, settings: s.settings } : s.status[name]) : undefined))
  const subscribed = live != null && !ONCE.has(name) && !partlySubscribed(name)
  const value = subscribed ? live : (polled ?? (name === 'configfile' ? live : undefined))
  return (
    <div>
      <button className="vo-key flex items-center gap-1 font-semibold" onClick={onToggle} aria-expanded={open}>
        {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        {name}
      </button>
      {open && (value ? <Fields value={value} path={[name]} query={query} onPick={onPick} depth={1} /> : <div className="pl-5 text-ink-3">{t('common.loading')}</div>)}
    </div>
  )
}

const Fields = memo(function Fields({ value, path, query, onPick, depth }: { value: unknown; path: (string | number)[]; query: string; onPick: (p: string) => void; depth: number }) {
  const entries: [string | number, unknown][] = Array.isArray(value) ? value.map((v, i) => [i, v]) : Object.entries(value as object).sort(([a], [b]) => a.localeCompare(b))
  if (!entries.length) return <ul><li className="text-ink-3">{Array.isArray(value) ? '[ ]' : '{ }'}</li></ul>
  return (
    <ul>
      {entries.map(([k, v]) => (
        <Field key={k} k={k} v={v} path={[...path, k]} query={query} onPick={onPick} depth={depth} />
      ))}
    </ul>
  )
})

function contains(v: unknown, q: string, depth = 0): boolean {
  if (!q || depth > 6) return false
  if (v && typeof v === 'object') return Object.entries(v).some(([k, x]) => k.toLowerCase().includes(q) || contains(x, q, depth + 1))
  return false
}

function Field({ k, v, path, query, onPick, depth }: { k: string | number; v: unknown; path: (string | number)[]; query: string; onPick: (p: string) => void; depth: number }) {
  const nested = v != null && typeof v === 'object'
  const size = nested ? (Array.isArray(v) ? v.length : Object.keys(v as object).length) : 0
  // Open small objects near the top; big ones (bed mesh matrices, config sections) wait to be asked for.
  const [userOpen, setOpen] = useState<boolean | null>(null)
  const open = userOpen ?? ((depth < 2 && size <= 12) || (!!query && contains(v, query)))
  const hit = !!query && String(k).toLowerCase().includes(query)
  const label = <span className={hit ? 'rounded-sm bg-accent-tint text-accent-ink' : typeof k === 'number' ? 'text-ink-3' : ''}>{k}</span>
  if (!nested)
    return (
      <li>
        <button className="vo-key" onClick={() => onPick(collectorPath(path))} title={collectorPath(path)}>
          {label}
        </button>
        <span className="text-ink-3">: </span>
        <Value v={v} />
      </li>
    )
  return (
    <li>
      <button className="vo-key inline-flex items-center gap-0.5" onClick={() => setOpen(!open)} aria-expanded={open}>
        {open ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
        {label}
      </button>
      <span className="text-ink-3"> {Array.isArray(v) ? `[${size}]` : `{${size}}`}</span>
      {open && <Fields value={v} path={path} query={query} onPick={onPick} depth={depth + 1} />}
    </li>
  )
}

function Value({ v }: { v: unknown }) {
  // i18n-ignore: a JSON value
  if (v === null || v === undefined) return <span className="vo-null">null</span>
  if (typeof v === 'number') return <span className="vo-num">{Number.isInteger(v) ? v : Number(v.toFixed(6))}</span>
  if (typeof v === 'boolean') return <span className="vo-bool">{String(v)}</span>
  const s = String(v)
  return <span className="vo-str break-all">"{s.length > 400 ? `${s.slice(0, 400)}…` : s}"</span>
}
