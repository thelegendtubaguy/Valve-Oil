// Moonraker reads kept across screens: whole-root file lists, folders, print history, and disk usage. Each is read
// once and kept, so going back to Home or Files sends nothing while nothing has changed. Moonraker's change
// notifications keep them current. A change it can apply (a file created, changed, moved, or deleted) is applied to a
// kept list in place, and anything else marks the read stale, read again while something on screen shows it. Reads
// go stale when the connection drops, since changes can be missed meanwhile. Moonraker walks a whole root for a list,
// which takes seconds with a large library or a USB drive in gcodes (issue #489), so every screen and card that shows
// the same read shares one request.
import { useEffect, useSyncExternalStore } from 'react'
import { client } from './printer'
import { createStore, type Store } from '../lib/store'
import type { FileEntry } from './files'

/** A `notify_filelist_changed` item, as Moonraker sends it. */
export type FileChange = {
  action?: string
  item?: { root?: string; path?: string; modified?: number; size?: number; permissions?: string }
  source_item?: { root?: string; path?: string }
}

export const parentPath = (p: string) => (p.includes('/') ? p.slice(0, p.lastIndexOf('/')) : '')
/** Whether `p` is `dir` or inside it; everything is inside the root (''). */
export const isUnder = (p: string, dir: string) => dir === '' || p === dir || p.startsWith(`${dir}/`)

// Moonraker's own list of G-code extensions (file_manager.py VALID_GCODE_EXTS, with QIDI's .3mf): the gcodes root's
// list leaves out every other file.
const LISTED_GCODE = /\.(gcode|g|gco|ufp|nc|3mf)$/i

/** Whether Moonraker's whole-root list (server.files.list) has a file at this path. */
export function listedInRoot(root: string, path: string): boolean {
  if (path.split('/').includes('.git')) return false
  return root !== 'gcodes' || LISTED_GCODE.test(path)
}

/**
 * A whole-root list after one change, as Moonraker's next walk would give it; 'reload' when the change can't be
 * applied (a new folder, perhaps moved in with files or a USB drive mounted, or a whole-root update).
 */
export function applyToRootList(list: FileEntry[], root: string, c: FileChange): FileEntry[] | 'reload' {
  const item = c.item
  const source = c.source_item
  const here = item?.root === root
  const fromHere = source?.root === root
  if (!here && !fromHere) return list
  if (here && typeof item?.path !== 'string') return 'reload'
  const path = item?.path ?? ''
  const upsert = (l: FileEntry[]) => {
    if (!here || !listedInRoot(root, path)) return l
    const entry: FileEntry = { path, modified: item?.modified ?? 0, size: item?.size ?? 0, ...(item?.permissions != null ? { permissions: item.permissions } : {}) }
    const i = l.findIndex((f) => f.path === path)
    return i < 0 ? [...l, entry] : l.map((f, k) => (k === i ? entry : f))
  }
  switch (c.action) {
    case 'create_file':
    case 'modify_file':
      return upsert(list)
    case 'delete_file':
      return here ? list.filter((f) => f.path !== path) : list
    case 'move_file': {
      const from = fromHere && typeof source?.path === 'string' ? source.path : null
      return upsert(from == null ? list : list.filter((f) => f.path !== from))
    }
    case 'delete_dir':
      return here ? list.filter((f) => !isUnder(f.path, path) || path === '') : list
    case 'move_dir': {
      if (!fromHere || typeof source?.path !== 'string') return 'reload'
      const from = source.path
      const moved = list.filter((f) => from !== '' && isUnder(f.path, from))
      const rest = list.filter((f) => !moved.includes(f))
      if (!here) return rest
      return [...rest, ...moved.map((f) => ({ ...f, path: path + f.path.slice(from.length) })).filter((f) => listedInRoot(root, f.path))]
    }
    default:
      return 'reload'
  }
}

/**
 * Whether a change alters a folder's listing (server.files.get_directory): an entry in it, a sub-folder's entry
 * (whose modified time changes), or the folder itself or one it's in, deleted or moved.
 */
export function changesFolder(root: string, folder: string, c: FileChange): boolean {
  for (const it of [c.item, c.source_item]) {
    if (it?.root !== root) continue
    if (typeof it.path !== 'string') return true
    const p = it.path
    if (c.action !== 'create_file' && c.action !== 'modify_file' && c.action !== 'delete_file' && c.action !== 'move_file' && isUnder(folder, p)) return true
    const parent = parentPath(p)
    if (parent === folder || (p !== '' && parentPath(parent) === folder && parent !== '')) return true
  }
  return false
}

/** The gcodes paths a change makes metadata stale for: exact files, or everything under a folder. */
export function changedGcodes(c: FileChange): { exact: string[]; under: string[] } {
  const exact: string[] = []
  const under: string[] = []
  for (const it of [c.item, c.source_item]) {
    if (it?.root !== 'gcodes') continue
    if (typeof it.path !== 'string') under.push('')
    else if (c.action === 'create_file' || c.action === 'modify_file' || c.action === 'delete_file' || c.action === 'move_file') exact.push(it.path)
    else under.push(it.path)
  }
  return { exact, under }
}

// ---- reads kept across screens ----

export type ReadState<T> = {
  value: T | null
  /** The last read failed (the value, if any, is from before). */
  error: unknown
  /** The value may be out of date and is read again while shown. */
  stale: boolean
  loading: boolean
}

const reads = new Set<Read<unknown>>()
let epoch = 0
let wired = false

/** How many times the connection has opened. Kept results from an earlier connection may have missed changes. */
export const connectionEpoch = () => epoch

function wire() {
  if (wired) return
  wired = true
  client.onState((s) => {
    if (s === 'open') {
      epoch++
      for (const r of reads) r.refresh()
    } else for (const r of reads) r.invalidate()
  })
}

/**
 * One Moonraker read, kept until something marks it stale, then read again (at most once per `gapMs`) while
 * anything retains it. Changes that arrive while a read is under way are applied to its answer as well.
 */
export class Read<T> {
  private readonly store: Store<ReadState<T>>
  private refs = 0
  private flight = false
  private replay: ((v: T) => T)[] = []
  private staleAgain = false
  private failed = false
  private lastStart = -Infinity
  private timer: ReturnType<typeof setTimeout> | null = null
  /** Requests sent, for tests. */
  sent = 0

  constructor(
    private readonly load: () => Promise<T>,
    private readonly gapMs = 1000,
  ) {
    this.store = createStore<ReadState<T>>({ value: null, error: null, stale: true, loading: false })
    reads.add(this as Read<unknown>)
    wire()
  }

  get = () => this.store.get()
  subscribe = (fn: () => void) => this.store.subscribe(fn)
  get retained() {
    return this.refs > 0
  }

  /** Forgets this read, so nothing keeps it current any more. */
  dispose() {
    reads.delete(this as Read<unknown>)
    if (this.timer) clearTimeout(this.timer)
    this.timer = null
  }

  /** Something shows this read, so it's read now if it's stale. Returns the release. */
  retain(): () => void {
    this.refs++
    this.failed = false
    this.refresh()
    let done = false
    return () => {
      if (done) return
      done = true
      this.refs--
      if (!this.refs && this.timer) {
        clearTimeout(this.timer)
        this.timer = null
      }
    }
  }

  /** The kept value may be out of date. */
  invalidate() {
    if (this.flight) this.staleAgain = true
    if (!this.store.get().stale) this.store.set((s) => ({ ...s, stale: true }))
    this.failed = false
    this.refresh()
  }

  /** Sets the value as read from elsewhere just now (a reply that carries it). */
  put(value: T) {
    this.store.set((s) => ({ ...s, value, error: null, stale: this.flight ? s.stale : false }))
  }

  /** Applies a change to the kept value, and to the answer of a read under way. */
  patch(fn: (v: T) => T | 'reload') {
    const v = this.store.get().value
    if (this.flight) this.replay.push((x) => {
      const r = fn(x)
      if (r === 'reload') {
        this.staleAgain = true
        return x
      }
      return r
    })
    if (v == null) return
    const next = fn(v)
    if (next === 'reload') return this.invalidate()
    if (next !== v) this.store.set((s) => ({ ...s, value: next }))
  }

  /** Reads now, or once the gap since the last read has passed, when stale, retained, and connected. */
  refresh() {
    const s = this.store.get()
    if (!s.stale || this.flight || this.failed || !this.refs || client.state !== 'open') return
    const wait = this.lastStart + this.gapMs - Date.now()
    if (wait > 0) {
      this.timer ??= setTimeout(() => {
        this.timer = null
        this.refresh()
      }, wait)
      return
    }
    this.start()
  }

  private start() {
    this.flight = true
    this.staleAgain = false
    this.replay = []
    this.lastStart = Date.now()
    this.sent++
    this.store.set((s) => ({ ...s, loading: true }))
    const at = epoch
    this.load().then(
      (v) => {
        for (const p of this.replay) v = p(v)
        const lost = at !== epoch || client.state !== 'open'
        this.store.set({ value: v, error: null, stale: this.staleAgain || lost, loading: false })
      },
      (error) => {
        // No retry by itself. The next screen showing it, change, or connection reads again.
        this.failed = true
        this.store.set((s) => ({ ...s, error, stale: true, loading: false }))
      },
    ).finally(() => {
      this.flight = false
      this.replay = []
      this.refresh()
    })
  }
}

const EMPTY: ReadState<never> = { value: null, error: null, stale: true, loading: false }
const nothing = () => () => {}

/** A kept read's state, retained (read when stale) while mounted and `enabled`. */
export function useRead<T>(read: Read<T> | null, enabled = true): ReadState<T> {
  const state = useSyncExternalStore(read ? read.subscribe : nothing, read ? read.get : () => EMPTY as ReadState<T>)
  useEffect(() => (read && enabled ? read.retain() : undefined), [read, enabled])
  return state
}

/** Forgets every kept read, for tests. */
export function resetReadsForTests() {
  reads.clear()
  epoch = 0
  wired = false
}
