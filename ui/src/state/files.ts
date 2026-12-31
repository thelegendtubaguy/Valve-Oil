import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { afterKlipperAnswers, client, printer, useConnected, useFilesRev } from './printer'
import { isActive } from './job'
import { RpcError } from '../moonraker/client'
import { createStore, useStore } from '../lib/store'
import { applyToRootList, changedGcodes, changesFolder, connectionEpoch, isUnder, Read, useRead, type FileChange } from './file-cache'
import { recentJobs } from './history'
import { toast } from '../components/toast'
import { baseName, extOf, isLocked, joinPath, parentOf, rootProps, type FsEntry } from '../components/files/fs'
import { errorText, saveBlob, saveUrl } from '../lib/browser'
import { askBeforeUnload } from '../lib/page'
import { fmtSize } from '../lib/format'
import { record } from '../lib/json'
import { t } from '../i18n'

export type Thumbnail = { width: number; height: number; size: number; relative_path: string }

export type FileMeta = {
  filename: string
  modified?: number
  size?: number
  slicer?: string
  estimated_time?: number
  layer_height?: number
  first_layer_height?: number
  object_height?: number
  filament_total?: number
  filament_weight_total?: number
  filament_type?: string
  filament_name?: string
  filament_colors?: string[]
  extruder_colors?: string[]
  filament_change_count?: number
  referenced_tools?: number[]
  thumbnails?: Thumbnail[]
  job_id?: string | null
  print_start_time?: number | null
  // Moonraker passes through extra slicer fields; QIDI-specific ones are read where used.
  [key: string]: unknown
}

export type FileEntry = { path: string; modified: number; size: number; permissions?: string }

export type HistoryJob = {
  job_id: string
  filename: string
  status: 'completed' | 'cancelled' | 'error' | 'klippy_shutdown' | 'klippy_disconnect' | 'in_progress' | 'interrupted' | 'server_exit' | string
  start_time: number
  end_time: number | null
  print_duration: number
  total_duration: number
  filament_used: number
  metadata?: FileMeta
  exists?: boolean
}

export type FileHistory = { last: HistoryJob; count: number }

/**
 * Whether the file a job printed is gone: Moonraker has no metadata for it (`null`), or the file changed after the job
 * started, so it's another file of that name. Metadata not read yet (`undefined`) isn't gone.
 */
export function printedFileGone(meta: FileMeta | null | undefined, started?: number): boolean {
  return meta === null || (started != null && meta?.modified != null && meta.modified > started)
}

/**
 * Looks up a G-code file's last job and completed prints in print history (newest first). Moonraker keeps history by
 * file name, so a job that started before the file's modified time printed an earlier file of that name, deleted and
 * uploaded again or replaced, and isn't this file's. Fluidd gets the same from the file metadata's `job_id`, which
 * Moonraker drops when the file changes.
 */
export function fileHistory(jobs: HistoryJob[] | null): (path: string, modified: number) => FileHistory | undefined {
  const byName = new Map<string, HistoryJob[]>()
  for (const j of jobs ?? []) {
    const list = byName.get(j.filename)
    if (list) list.push(j)
    else byName.set(j.filename, [j])
  }
  return (path, modified) => {
    const own = byName.get(path)?.filter((j) => j.start_time >= modified)
    if (!own?.length) return undefined
    return { last: own[0], count: own.filter((j) => j.status === 'completed').length }
  }
}

// ---- metadata: kept per file until Moonraker reports that file changed. A lookup made on an earlier connection is
// checked against the next listing of its folder or root (same modified time), so a reconnect doesn't ask again for
// every file on screen. A file Moonraker has no metadata for (404) is asked about again after the next change in
// gcodes, or two minutes on. ----

type MetaEntry = { meta: FileMeta | null; epoch: number; at: number }
const metaCache = new Map<string, MetaEntry>()
const metaSubs = new Map<string, Set<() => void>>()
const inflight = new Map<string, Promise<FileMeta | null>>()
// Paths reported changed while their metadata was being read, whose answer may be from before the change.
const changedInFlight = new Set<string>()
// Files viewed over a long session. The oldest are forgotten past this.
const META_KEEP = 3000
const MISSING_RETRY_MS = 120_000

function metaChanged(path: string) {
  for (const fn of metaSubs.get(path) ?? []) fn()
}

function setMeta(path: string, entry: MetaEntry) {
  metaCache.delete(path)
  metaCache.set(path, entry)
  if (metaCache.size > META_KEEP) {
    const oldest = metaCache.keys().next().value
    if (oldest != null && oldest !== path) metaCache.delete(oldest)
  }
  metaChanged(path)
}

function dropMeta(path: string) {
  if (inflight.has(path)) changedInFlight.add(path)
  if (metaCache.delete(path)) metaChanged(path)
}

const metaFresh = (e: MetaEntry | undefined): e is MetaEntry => !!e && e.epoch === connectionEpoch() && (e.meta !== null || Date.now() - e.at < MISSING_RETRY_MS)

// gcodes listings being read. A lookup from an earlier connection waits for them, which may confirm it unchanged.
const listings = new Set<Promise<unknown>>()
function trackListing<T>(p: Promise<T>): Promise<T> {
  listings.add(p)
  const done = () => listings.delete(p)
  p.then(done, done)
  return p
}

/** Marks metadata kept from an earlier connection current again where a listing shows the same modified time. */
function confirmMeta(files: { path: string; modified: number }[]) {
  const now = connectionEpoch()
  for (const f of files) {
    const e = metaCache.get(f.path)
    if (e && e.epoch !== now && e.meta && e.meta.modified === f.modified) e.epoch = now
  }
}

/** Metadata Moonraker sent inline in a folder listing, kept as if looked up. */
function keepListedMeta(files: FsEntry[]) {
  const now = connectionEpoch()
  for (const f of files) if (f.meta && !inflight.has(f.path)) setMeta(f.path, { meta: f.meta, epoch: now, at: Date.now() })
}

/**
 * A G-code file's metadata, null when Moonraker has none for it. Kept per file and read again only once Moonraker
 * reports the file changed (or with `force`). A failed request (no connection) isn't kept, and answers null.
 */
export function fetchMeta(filename: string, force = false): Promise<FileMeta | null> {
  const hit = metaCache.get(filename)
  if (!force && metaFresh(hit)) return Promise.resolve(hit.meta)
  let p = inflight.get(filename)
  if (p) return p
  p = (async () => {
    // After Klipper's state, which Moonraker would otherwise answer late behind a screenful of these.
    await afterKlipperAnswers()
    if (!force && hit?.meta && hit.epoch !== connectionEpoch()) {
      // Kept from an earlier connection. The listing a screen is reading may confirm it (after its effects run).
      await new Promise((r) => setTimeout(r, 0))
      await Promise.allSettled([...listings])
      const now = metaCache.get(filename)
      if (metaFresh(now)) return now.meta
    }
    const epoch = connectionEpoch()
    changedInFlight.delete(filename)
    try {
      const meta = await client.call<FileMeta>('server.files.metadata', { filename })
      setMeta(filename, { meta, epoch: changedInFlight.has(filename) ? -1 : epoch, at: Date.now() })
      return meta
    } catch (e) {
      if (e instanceof RpcError && e.code === 404) {
        setMeta(filename, { meta: null, epoch: changedInFlight.has(filename) ? -1 : epoch, at: Date.now() })
        return null
      }
      return hit?.meta ?? null
    }
  })().finally(() => {
    inflight.delete(filename)
    changedInFlight.delete(filename)
  })
  inflight.set(filename, p)
  return p
}

function subscribeMeta(path: string | null | undefined) {
  return (fn: () => void) => {
    if (!path) return () => {}
    let set = metaSubs.get(path)
    if (!set) metaSubs.set(path, (set = new Set()))
    set.add(fn)
    return () => {
      set.delete(fn)
      if (!set.size) metaSubs.delete(path)
    }
  }
}

/** A file's metadata: undefined until Moonraker answers, null when it has none for the file (or no file is given). */
export function useFileMeta(filename: string | null | undefined): FileMeta | null | undefined {
  const open = useConnected()
  const subscribe = useMemo(() => subscribeMeta(filename), [filename])
  const entry = useSyncExternalStore(subscribe, () => (filename ? metaCache.get(filename) : undefined))
  useEffect(() => {
    if (filename && open && !metaFresh(entry)) void fetchMeta(filename)
  }, [filename, open, entry])
  // While a changed file is read again, what it showed stays rather than flashing empty.
  const last = useRef<{ name: string; meta: FileMeta | null } | null>(null)
  if (!filename) return null
  if (entry) last.current = { name: filename, meta: entry.meta }
  else if (last.current?.name === filename) return last.current.meta
  return entry?.meta
}

const NO_METAS: Record<string, FileMeta | null | undefined> = {}
/** The metadata of several files by name, each as useFileMeta gives one's. */
export function useFilesMeta(names: readonly string[]): Record<string, FileMeta | null | undefined> {
  const open = useConnected()
  const key = [...new Set(names)].sort().join('\n')
  const files = useMemo(() => (key ? key.split('\n') : []), [key])
  const subscribe = useMemo(
    () => (fn: () => void) => {
      const off = files.map((f) => subscribeMeta(f)(fn))
      return () => off.forEach((stop) => stop())
    },
    [files],
  )
  const last = useRef<{ files: string[]; entries: (MetaEntry | undefined)[]; metas: Record<string, FileMeta | null | undefined> }>({ files: [], entries: [], metas: NO_METAS })
  const metas = useSyncExternalStore(subscribe, () => {
    const entries = files.map((f) => metaCache.get(f))
    if (last.current.files !== files || entries.some((e, i) => e !== last.current.entries[i])) {
      // While a changed file is read again, what it showed stays.
      last.current = { files, entries, metas: Object.fromEntries(files.map((f, i) => [f, entries[i] ? entries[i].meta : last.current.metas[f]])) }
    }
    return last.current.metas
  })
  useEffect(() => {
    if (open) for (const f of files) if (!metaFresh(metaCache.get(f))) void fetchMeta(f)
  }, [files, open, metas])
  return metas
}

/**
 * Where to look in the gcodes root for the file a printer or history file name refers to, best first. Names are
 * usually relative to the gcodes root already. QIDI's power-loss resume prints its copy of the file in
 * ~/printer_data/.cache/, so print_stats and history name that absolute path instead, by base name only: the file
 * is the newest earlier job of the same base name (its folder included) that started after the file was last
 * changed, or else a file of that name at the top of the gcodes root.
 */
export function gcodesCandidates(name: string, jobs: readonly HistoryJob[]): { path: string; before?: number }[] {
  if (!name.startsWith('/')) return [{ path: name }]
  const inRoot = /^.*?\/printer_data\/gcodes\/(.+)$/.exec(name)
  if (inRoot) return [{ path: inRoot[1] }]
  const base = baseName(name)
  const earlier = jobs.find((j) => !j.filename.startsWith('/') && baseName(j.filename) === base)
  return [...(earlier ? [{ path: earlier.filename, before: earlier.start_time }] : []), ...(earlier?.filename === base ? [] : [{ path: base }])]
}

const resolved = new Map<string, Promise<string | null>>()

/**
 * The gcodes-root path of the file a printer or history file name refers to, or null when there's none. Looked up
 * once for each `filesRev`, so a file uploaded or deleted since is seen.
 */
export function resolveGcodesFile(name: string, filesRev = 0): Promise<string | null> {
  const key = `${filesRev}:${name}`
  let p = resolved.get(key)
  if (p) return p
  // Lookups of earlier revisions are done with.
  for (const k of resolved.keys()) if (!k.startsWith(`${filesRev}:`)) resolved.delete(k)
  p = Promise.resolve(afterKlipperAnswers())
    .then(() => recentJobs(50))
    .then(async (jobs) => {
      for (const c of gcodesCandidates(name, jobs)) {
        const meta = await fetchMeta(c.path)
        // A file changed after that job started isn't the one it printed.
        if (meta && (c.before == null || meta.modified == null || meta.modified <= c.before)) return c.path
      }
      return null
    })
  resolved.set(key, p)
  // Not found, perhaps only because the connection dropped: look again next time.
  p.then((path) => path == null && resolved.get(key) === p && resolved.delete(key))
  return p
}

/**
 * The gcodes-root path for a printer or history file name (see `gcodesCandidates`): the name itself when it's
 * relative already; for an absolute one, undefined while it's looked up, then the file or null when there's none.
 */
export function useGcodesFile(name: string | null | undefined): string | null | undefined {
  const filesRev = useFilesRev()
  const open = useConnected()
  const absolute = !!name && name.startsWith('/')
  const [found, setFound] = useState<{ name: string; path: string | null } | null>(null)
  useEffect(() => {
    if (!absolute || !open) return
    let live = true
    resolveGcodesFile(name, filesRev).then((path) => live && setFound({ name, path }))
    return () => {
      live = false
    }
  }, [absolute, name, filesRev, open])
  if (!name) return null
  if (!absolute) return name
  return found?.name === name ? found.path : undefined
}

/**
 * URL of the smallest thumbnail at least `minWidth` CSS pixels wide on this screen (up to 400 px wide, as larger
 * ones are for other uses), else the largest, resolved relative to the G-code file's folder. QIDI's Moonraker gives a
 * `.3mf`'s thumbnail from the G-code folder itself (`.thumbs/USB/part.gcode/plate_1.png` for `USB/part.gcode.3mf`).
 * The file's modified time is in the URL, so a file uploaded again under the same name shows its new picture and
 * the browser keeps the picture rather than asking Moonraker again.
 */
export function thumbnailUrl(filename: string, meta: FileMeta | null | undefined, minWidth = 0): string | null {
  const thumbs = meta?.thumbnails
  if (!thumbs?.length) return null
  const dpr = typeof window === 'undefined' ? 1 : Math.min(window.devicePixelRatio || 1, 3)
  const target = Math.min(minWidth * Math.max(1, dpr), Math.max(400, minWidth))
  const cap = Math.max(400, target)
  const asc = [...thumbs].sort((a, b) => a.width - b.width)
  const desc = [...asc].reverse()
  const pick = asc.find((t) => t.width >= target && t.width <= cap) ?? desc.find((t) => t.width >= minWidth && t.width <= cap) ?? desc[0]
  const folder = /\.3mf$/i.test(filename) ? '' : parentOf(filename)
  const url = client.fileUrl('gcodes', joinPath(folder, pick.relative_path))
  return meta?.modified != null ? `${url}?v=${meta.modified}` : url
}

// ---- shared requests: callers of the same request while it waits or runs share it (issue #489) ----

type SharedCall = { rev: number; sent: boolean; result: Promise<unknown> }
const sharedCalls = new Map<string, SharedCall>()

/**
 * `method` with `params`, one request at a time for every caller. A caller joins the request waiting to be sent, or
 * the one under way when it was sent at `rev` or later; otherwise one request is sent once the one under way ends, for
 * it and every caller after it.
 */
export function callShared<R>(method: string, params: Record<string, unknown>, rev: number): Promise<R> {
  const key = `${method} ${JSON.stringify(params)}`
  const current = sharedCalls.get(key)
  if (current && (!current.sent || current.rev >= rev)) {
    current.rev = Math.max(current.rev, rev)
    return current.result as Promise<R>
  }
  const call: SharedCall = { rev, sent: false, result: Promise.resolve() }
  const before = current ? current.result.catch(() => undefined) : Promise.resolve()
  call.result = before.then(() => {
    call.sent = true
    return client.call<R>(method, params)
  })
  sharedCalls.set(key, call)
  const done = () => sharedCalls.get(key) === call && sharedCalls.delete(key)
  call.result.then(done, done)
  return call.result as Promise<R>
}

// ---- whole-root lists (server.files.list), kept and changed in place as Moonraker reports changes ----

const rootLists = new Map<string, Read<FileEntry[]>>()

/** The kept whole-root list of `root`. */
export function rootList(root: string): Read<FileEntry[]> {
  let read = rootLists.get(root)
  if (!read) {
    read = new Read<FileEntry[]>(async () => {
      // The first read on a connection waits for Klipper's state, so Moonraker answers that first.
      await afterKlipperAnswers()
      const list = trackListing(client.call<FileEntry[]>('server.files.list', { root }))
      const files = await list
      if (root === 'gcodes') confirmMeta(files)
      return files
    })
    rootLists.set(root, read)
  }
  return read
}

/** A root's whole list, while `enabled`: null until read, empty when the read fails. */
function useRootList(root: string, enabled: boolean): FileEntry[] | null {
  const s = useRead(rootList(root), enabled)
  return s.value ?? (s.error ? EMPTY_LIST : null)
}
const EMPTY_LIST: FileEntry[] = []

const printable = (f: FileEntry) => /\.(gcode|g|gco|gcode\.3mf)$/i.test(f.path) && !f.path.startsWith('.')

/** The printable files in gcodes, for Home's recent files and the queue; read while `enabled`. */
export function useFiles(enabled = true) {
  const all = useRootList('gcodes', enabled)
  const list = useMemo(() => all && all.filter(printable), [all])
  return useWithoutDeleted('gcodes', list)
}

export { useHistory } from './history'

// ---- deletes, hidden at once: Moonraker drops a file from its lists only once the delete has run and the list is
// read again, so a deleted file stayed on screen for a moment. It's hidden from the start, and comes back if the
// delete fails. Each is the file as it was (its modified time), so a new file of the same name shows straight away. ----

type Deleting = { root: string; path: string; modified?: number }
const deleting = createStore<Deleting[]>([])
// After this, a delete that went through has long since left Moonraker's lists.
const DELETE_HIDE_MS = 60_000

/** Hides these entries of a root from every file list until their deletes end. Returns a function that shows them again. */
export function hideDeleted(root: string, entries: { path: string; modified?: number }[]): () => void {
  const added = entries.map((e): Deleting => ({ root, path: e.path, modified: e.modified }))
  deleting.set((d) => [...d, ...added])
  const show = () => deleting.set((d) => d.filter((x) => !added.includes(x)))
  setTimeout(show, DELETE_HIDE_MS)
  return show
}

function isDeleted(list: Deleting[], root: string, e: { path: string; modified?: number }) {
  return list.some((d) => d.root === root && ((d.path === e.path && (d.modified == null || e.modified == null || d.modified === e.modified)) || e.path.startsWith(`${d.path}/`)))
}

/** `list` without the entries being deleted. */
export function useWithoutDeleted<T extends { path: string; modified?: number }>(root: string, list: T[] | null): T[] | null {
  const d = useStore(deleting, (x) => x)
  return useMemo(() => (list && d.length ? list.filter((e) => !isDeleted(d, root, e)) : list), [list, d, root])
}

// ---------------------------------------------------------------------------------------------------------------
// Any root: directories, file operations, uploads, and downloads, for the file browser and the editor. Paths are
// relative to the root; Moonraker's file methods take them with the root in front.

export type DiskUsage = { total: number; used: number; free: number }
export type Directory = { dirs: FsEntry[]; files: FsEntry[]; disk: DiskUsage | null; permissions: string }

type RawDir = { dirname: string; modified: number; size: number; permissions: string }
type RawFile = { filename: string; modified: number; size: number; permissions: string } & Record<string, unknown>

// ---- disk usage of the gcodes root, for the top bar's health: read again after changes in gcodes at most every
// 30 s, and taken from any listing of the gcodes root on the way. ----

const gcodesDisk = new Read<DiskUsage | null>(
  () => client.call<{ disk_usage?: DiskUsage }>('server.files.get_directory', { path: 'gcodes', extended: false }).then((r) => r.disk_usage ?? null),
  30_000,
)

/** Disk usage of the gcodes root, null until read or when Moonraker doesn't say. */
export function useGcodesDisk(): DiskUsage | null {
  return useRead(gcodesDisk).value
}

// ---- folders (server.files.get_directory), kept until a change in them ----

type Folder = { root: string; path: string; read: Read<Directory> }
const folders = new Map<string, Folder>()
// Folders not on screen are kept up to this many, the least recently opened dropped first.
const FOLDERS_KEEP = 40

/** The kept read of one folder, as useDirectory takes it. */
export function folderRead(root: string, path: string, extended: boolean): Read<Directory> {
  const key = `${extended ? 'x' : '-'}${root}/${path}`
  const had = folders.get(key)
  if (had) {
    folders.delete(key)
    folders.set(key, had)
    return had.read
  }
  const read = new Read<Directory>(async () => {
    const reply = client.call<{ dirs: RawDir[]; files: RawFile[]; disk_usage?: DiskUsage; root_info?: { permissions: string } }>('server.files.get_directory', { path: joinPath(root, path), extended })
    const r = await (root === 'gcodes' ? trackListing(reply) : reply)
    const dirs = r.dirs.map((d): FsEntry => ({ kind: 'dir', name: d.dirname, path: joinPath(path, d.dirname), modified: d.modified, size: d.size, permissions: d.permissions ?? 'rw' }))
    const files = r.files.map((f): FsEntry => {
      const { filename, modified, size, permissions, ...rest } = f
      const p = joinPath(path, filename)
      return { kind: 'file', name: filename, path: p, modified, size, permissions: permissions ?? 'rw', meta: root === 'gcodes' && extended && Object.keys(rest).length ? ({ ...rest, filename: p, modified, size } as FileMeta) : undefined }
    })
    if (root === 'gcodes') {
      confirmMeta(files)
      keepListedMeta(files)
      if (path === '' && r.disk_usage) gcodesDisk.put(r.disk_usage)
    }
    return { dirs, files, disk: r.disk_usage ?? null, permissions: r.root_info?.permissions ?? 'rw' }
  })
  folders.set(key, { root, path, read })
  if (folders.size > FOLDERS_KEEP) {
    for (const [k, f] of folders) {
      if (folders.size <= FOLDERS_KEEP) break
      if (!f.read.retained) {
        folders.delete(k)
        f.read.dispose()
      }
    }
  }
  return read
}

/**
 * One folder of a root, with G-code metadata inline unless `extended` is false; kept, and read again when Moonraker
 * reports a change in it.
 */
export function useDirectory(root: string, path: string, { extended = true }: { extended?: boolean } = {}) {
  const read = useMemo(() => folderRead(root, path, extended), [root, path, extended])
  const s = useRead(read)
  const current = s.error ? null : s.value
  // A stale folder stays on screen only until the new one loads, so moving between folders doesn't flash empty.
  const shown = useRef<Directory | null>(null)
  if (current || s.error) shown.current = current
  const raw = current ?? shown.current
  const dirs = useWithoutDeleted(root, raw?.dirs ?? null)
  const files = useWithoutDeleted(root, raw?.files ?? null)
  const dir = useMemo(() => (raw && dirs && files ? { ...raw, dirs, files } : raw), [raw, dirs, files])
  const error = s.error && !s.loading ? errorText(s.error) : null
  return { dir, error, loading: !current && !error }
}

/** Every file in a root (server.files.list), for searching across folders; read while `enabled`. */
export const useRootFiles = (root: string, enabled = true) => useWithoutDeleted(root, useRootList(root, enabled))

// ---- Moonraker's change notifications, applied to everything kept ----

function fileChanged(change: FileChange | undefined) {
  // A change that doesn't say where is taken as a whole-root change in gcodes.
  const c: FileChange = change?.item?.root || change?.source_item?.root ? change! : { action: 'root_update', item: { root: 'gcodes', path: '' } }
  for (const [root, read] of rootLists) read.patch((l) => applyToRootList(l, root, c))
  for (const f of folders.values()) if (changesFolder(f.root, f.path, c)) f.read.invalidate()
  const { exact, under } = changedGcodes(c)
  if (!exact.length && !under.length) return
  for (const p of exact) dropMeta(p)
  for (const [p, e] of [...metaCache]) if (e.meta === null || under.some((u) => isUnder(p, u))) dropMeta(p)
  gcodesDisk.invalidate()
}

client.on('notify_filelist_changed', (p) => fileChanged(p[0] as FileChange | undefined))

/** Refuses writes over files Valve Oil UI must leave alone (config/fluidd.cfg). */
function guard(root: string, path: string) {
  if (isLocked(root, path)) throw new Error(t('files.ops.locked'))
}

export async function moveItem(root: string, from: string, to: string) {
  guard(root, from)
  guard(root, to)
  await client.call('server.files.move', { source: joinPath(root, from), dest: joinPath(root, to) })
}

export async function copyItem(root: string, from: string, to: string) {
  guard(root, to)
  await client.call('server.files.copy', { source: joinPath(root, from), dest: joinPath(root, to) })
}

/** Deletes a file or folder, hidden from the lists from the start and shown again if the delete fails. */
export async function deleteItem(root: string, e: Pick<FsEntry, 'kind' | 'path'> & { modified?: number }) {
  guard(root, e.path)
  const show = hideDeleted(root, [e])
  try {
    if (e.kind === 'dir') await client.call('server.files.delete_directory', { path: joinPath(root, e.path), force: true })
    else await client.call('server.files.delete_file', { path: joinPath(root, e.path) })
  } catch (err) {
    show()
    throw err
  }
}

export async function makeDir(root: string, path: string) {
  await client.call('server.files.post_directory', { path: joinPath(root, path) })
}

/** Rescans a G-code file's metadata, as Fluidd's Refresh Metadata. */
export async function rescanMeta(filename: string) {
  const m = await client.call<FileMeta>('server.files.metascan', { filename })
  setMeta(filename, { meta: m, epoch: connectionEpoch(), at: Date.now() })
  return m
}

/** A file's contents as text, never cached, for the editor. */
export async function readText(root: string, path: string): Promise<string> {
  const r = await fetch(client.fileUrl(root, path), { cache: 'no-store' })
  if (!r.ok) throw new Error(t('files.ops.open_failed', { path, status: r.status }))
  return r.text()
}

/** Saves text over a file by uploading it to the same path, as Fluidd's editor does. */
export async function writeText(root: string, path: string, text: string) {
  guard(root, path)
  await uploadOne(new File([text], baseName(path)), root, parentOf(path), false)
}

/** Downloads one file. Moonraker sends it as an attachment, so the browser saves it rather than opening it. */
export const downloadFile = (root: string, path: string) => saveUrl(client.fileUrl(root, path), baseName(path))

/** A zip's name: the one item's name, or else `fallback`, with the time it was made. */
export function zipName(items: Pick<FsEntry, 'name'>[], fallback: string) {
  const stamp = new Date().toISOString().replace(/[-:]/g, '').replace('T', '_').slice(0, 15)
  return items.length === 1 ? `${items[0].name}-${stamp}.zip` : `${fallback && `${fallback}-`}${stamp}.zip`
}

type ZipItem = Pick<FsEntry, 'kind' | 'name' | 'path' | 'size'>

/**
 * Downloads several items as one zip: Moonraker zips them into the folder (server.files.zip), the browser fetches
 * the archive, and the archive is deleted again, hidden from the lists meanwhile. Read-only roots can't hold the
 * archive, so their files download one by one.
 */
export async function downloadZip(root: string, dir: string, items: ZipItem[]) {
  if (rootProps(root).readonly) {
    for (const e of items.filter((x) => x.kind === 'file')) downloadFile(root, e.path)
    return
  }
  const name = zipName(items, baseName(dir) || root)
  const dest = joinPath(dir, name)
  // Not hideDeleted, which shows the file again after a minute. A large archive takes longer to download.
  const hidden: Deleting = { root, path: dest }
  deleting.set((d) => [...d, hidden])
  try {
    await createZip(root, dest, items)
    try {
      const r = await fetch(client.fileUrl(root, dest), { cache: 'no-store' })
      if (!r.ok) throw new Error(t('files.ops.download_failed', { name, status: r.status }))
      saveBlob(await r.blob(), name)
    } finally {
      await deleteItem(root, { kind: 'file', path: dest }).catch(() => {})
    }
  } finally {
    deleting.set((d) => d.filter((x) => x !== hidden))
  }
}

// A stored zip leaves at least this much of the printer's disk free, for a print's logs and timelapse frames.
const ZIP_LEAVES_FREE = 500e6

/**
 * Zips items into `dest`. While a print runs the files are stored rather than compressed, which leaves the printer's
 * CPU to Klipper; the archive is larger. Timelapses always are, as videos and pictures don't compress. A stored zip is
 * as large as its files, so one that doesn't fit is refused first: Moonraker leaves a part-written zip on the disk.
 */
export async function createZip(root: string, dest: string, items: ZipItem[]) {
  guard(root, dest)
  const stored = root === 'timelapse' || isActive(printer.get().status.print_stats?.state)
  if (stored) {
    const size = items.reduce((sum, e) => sum + e.size, 0)
    const { disk_usage: disk } = await client.call<{ disk_usage?: DiskUsage }>('server.files.get_directory', { path: root, extended: false })
    if (disk && size > disk.free - ZIP_LEAVES_FREE) throw new Error(t('files.ops.zip_no_space', { size: fmtSize(size) }))
  }
  await client.call('server.files.zip', { dest: joinPath(root, dest), items: items.map((e) => joinPath(root, e.path)), store_only: stored }, 10 * 60 * 1000)
}

// ---- uploads, one at a time with progress, as Fluidd does: parallel uploads upset Moonraker and Klipper ----

export type Upload = { id: number; name: string; root: string; size: number; loaded: number; state: 'waiting' | 'sending' | 'done' | 'failed' | 'cancelled'; error?: string; xhr?: XMLHttpRequest }
export type FileWithPath = { file: File; path: string }

const uploads = createStore<Upload[]>([])
let uploadId = 0
/** The upload batches still to send, one after another. */
let uploadQueue: Promise<unknown> = Promise.resolve()
export const useUploads = () => useStore(uploads, (u) => u)

function patchUpload(id: number, p: Partial<Upload>) {
  uploads.set((list) => list.map((u) => (u.id === id ? { ...u, ...p } : u)))
}

// Upload progress events come tens of times a second; the list shows a few a second.
const PROGRESS_EVERY_MS = 250
const progressShown = new Map<number, number>()
function uploadProgress(id: number, loaded: number, total: number) {
  const now = Date.now()
  if (loaded < total && now - (progressShown.get(id) ?? 0) < PROGRESS_EVERY_MS) return
  progressShown.set(id, now)
  patchUpload(id, { loaded })
}

export function cancelUpload(id: number) {
  const u = uploads.get().find((x) => x.id === id)
  u?.xhr?.abort()
  patchUpload(id, { state: 'cancelled', xhr: undefined })
}

/** An upload that hasn't finished: waiting its turn or sending. */
export const isPending = (u: Upload) => u.state === 'waiting' || u.state === 'sending'

export function clearUploads() {
  uploads.set((list) => list.filter(isPending))
}

// Every upload goes through uploadOne, also one that isn't in the list. Closing the tab, reloading it, or going to another
// printer would end it.
let sending = 0
if (typeof window !== 'undefined') askBeforeUnload(() => sending > 0 || uploads.get().some(isPending))

/** Uploads one file into a folder of a root, without the upload list, for a file Valve Oil UI makes itself. */
export function uploadFile(file: File, root: string, dir: string): Promise<void> {
  return uploadOne(file, root, dir, false)
}

function uploadOne(file: File, root: string, dir: string, print: boolean, id?: number): Promise<void> {
  guard(root, joinPath(dir, file.name))
  const form = new FormData()
  form.append('root', root)
  if (dir) form.append('path', dir)
  if (print) form.append('print', 'true')
  form.append('file', file, file.name)
  sending++
  return new Promise<void>((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `${client.httpBase}/server/files/upload`)
    if (id != null) {
      patchUpload(id, { state: 'sending', xhr })
      xhr.upload.onprogress = (e) => e.lengthComputable && uploadProgress(id, e.loaded, e.total)
    }
    xhr.onload = () => {
      if (xhr.status < 300) return resolve()
      let msg = t('files.ops.upload_failed_status', { status: xhr.status })
      try {
        const message = record(record(JSON.parse(xhr.responseText)).error).message
        if (typeof message === 'string') msg = message
      } catch {}
      reject(new Error(msg))
    }
    xhr.onerror = () => reject(new Error(t('files.ops.upload_failed')))
    xhr.onabort = () => reject(new DOMException('Cancelled', 'AbortError'))
    xhr.send(form)
  }).finally(() => sending--)
}

/**
 * Uploads files into a folder of a root, keeping each file's own sub-path (folder uploads). The gcodes root takes
 * only printable files. With `print`, a single file starts printing once Moonraker has it.
 */
export async function uploadFiles(root: string, dir: string, items: (File | FileWithPath)[], print = false): Promise<number> {
  let list = items.map((x) => (x instanceof File ? { file: x, path: '' } : x))
  const { accepts } = rootProps(root)
  if (root === 'gcodes') {
    const skipped = list.filter((x) => !accepts.includes(extOf(x.file.name)))
    if (skipped.length) toast(skipped.length === 1 ? t('files.ops.not_gcode_named', { name: skipped[0].file.name }) : t('files.ops.not_gcode_files', { count: skipped.length }), 'error')
    list = list.filter((x) => accepts.includes(extOf(x.file.name)))
  }
  const locked = list.filter((x) => isLocked(root, joinPath(dir, x.path, x.file.name)))
  if (locked.length) toast(t('files.ops.upload_locked'), 'error')
  list = list.filter((x) => !locked.includes(x))
  if (list.length !== 1) print = false
  const queued = list.map((x) => ({ ...x, id: ++uploadId }))
  uploads.set((u) => [...u.filter(isPending), ...queued.map((q): Upload => ({ id: q.id, name: joinPath(dir, q.path, q.file.name), root, size: q.file.size, loaded: 0, state: 'waiting' }))])
  // A drop while an earlier one is still sending waits for it.
  const batch = uploadQueue.then(async () => {
    let done = 0
    for (const q of queued) {
      if (uploads.get().find((u) => u.id === q.id)?.state !== 'waiting') continue
      try {
        await uploadOne(q.file, root, joinPath(dir, q.path), print, q.id)
        progressShown.delete(q.id)
        patchUpload(q.id, { state: 'done', loaded: q.file.size, xhr: undefined })
        done++
      } catch (e) {
        progressShown.delete(q.id)
        if (e instanceof DOMException && e.name === 'AbortError') patchUpload(q.id, { state: 'cancelled', xhr: undefined })
        else patchUpload(q.id, { state: 'failed', error: errorText(e), xhr: undefined })
      }
    }
    return done
  })
  uploadQueue = batch.catch(() => {})
  const done = await batch
  // Finished uploads clear themselves a little later; failures stay until dismissed.
  setTimeout(() => uploads.set((u) => u.filter((x) => !(queued.some((q) => q.id === x.id) && (x.state === 'done' || x.state === 'cancelled')))), 4000)
  return done
}
