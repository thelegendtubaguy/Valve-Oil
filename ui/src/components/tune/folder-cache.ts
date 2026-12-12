// The shared folder listings behind tune-dirs.ts, apart from the connection so they can be tested.
export type FolderFile = { name: string; path: string; modified: number; size: number }

/** A folder's files, null until the first listing answers; a folder that doesn't exist yet lists as empty. */
export type FolderState = { files: FolderFile[] | null }

export type FileChange = { action?: unknown; item?: { root?: unknown; path?: unknown }; source_item?: { root?: unknown; path?: unknown } }

/** Files whose writes never change what a listing is used for: a write's temporary file (`.<name>.tmp`). */
const TEMPORARY = /^\..*\.tmp$/

/** The least time between two reads of one folder. */
export const FOLDER_EVERY_MS = 1000

type Folder = {
  root: string
  path: string
  state: FolderState
  /** A change came in since the listing was read, or it was never read. */
  stale: boolean
  inflight: boolean
  /** When the last read started. */
  readAt: number
  timer: ReturnType<typeof setTimeout> | null
  users: number
  /** Names whose changes this folder doesn't list again for, such as phase correction's progress.json. */
  ignore: (name: string) => boolean
  listeners: Set<() => void>
}

export type FolderEnv = {
  list(root: string, path: string): Promise<FolderFile[]>
  connected(): boolean
  now(): number
  setTimeout(fn: () => void, ms: number): ReturnType<typeof setTimeout>
  clearTimeout(id: ReturnType<typeof setTimeout>): void
}

const NONE = () => false

export class FolderCache {
  private folders = new Map<string, Folder>()

  constructor(private env: FolderEnv) {}

  private folder(root: string, path: string, ignore?: (name: string) => boolean): Folder {
    const key = `${root}/${path}`
    let f = this.folders.get(key)
    if (!f) {
      f = { root, path, state: { files: null }, stale: true, inflight: false, readAt: -Infinity, timer: null, users: 0, ignore: ignore ?? NONE, listeners: new Set() }
      this.folders.set(key, f)
    } else if (ignore) f.ignore = ignore
    return f
  }

  get(root: string, path: string): FolderState {
    return this.folder(root, path).state
  }

  /** Watches a folder: reads it now if it isn't current, and again on each change while watched. */
  subscribe(root: string, path: string, fn: () => void, ignore?: (name: string) => boolean) {
    const f = this.folder(root, path, ignore)
    f.listeners.add(fn)
    f.users++
    this.update(f)
    return () => {
      f.listeners.delete(fn)
      f.users--
      if (!f.users && f.timer) {
        this.env.clearTimeout(f.timer)
        f.timer = null
      }
    }
  }

  /** Reads a folder again now (as when a run starts), whatever has been reported. */
  refresh(root: string, path: string) {
    const f = this.folder(root, path)
    f.stale = true
    f.readAt = -Infinity
    this.update(f)
  }

  /** Moonraker's notify_filelist_changed: marks the folders it touches, and reads the watched ones again. */
  changed(change: FileChange | undefined) {
    const items = [change?.item, change?.source_item].filter((i): i is NonNullable<typeof i> => !!i)
    const unknown = !items.some((i) => typeof i.root === 'string' && typeof i.path === 'string')
    for (const f of this.folders.values()) {
      if (unknown || items.some((i) => touches(f, i.root, i.path))) {
        f.stale = true
        this.update(f)
      }
    }
  }

  /** The connection came back: anything may have changed meanwhile. */
  reconnected() {
    for (const f of this.folders.values()) {
      f.stale = true
      f.readAt = -Infinity
      this.update(f)
    }
  }

  /** Reads a watched, stale folder now, or once a second has passed since its last read. */
  private update(f: Folder) {
    if (!f.stale || !f.users || f.inflight || f.timer || !this.env.connected()) return
    const wait = f.readAt + FOLDER_EVERY_MS - this.env.now()
    if (wait > 0) {
      f.timer = this.env.setTimeout(() => {
        f.timer = null
        this.update(f)
      }, wait)
      return
    }
    f.stale = false
    f.inflight = true
    f.readAt = this.env.now()
    this.env
      .list(f.root, f.path)
      .catch(() => [] as FolderFile[])
      .then((files) => {
        f.inflight = false
        f.state = { files }
        for (const fn of f.listeners) fn()
        this.update(f)
      })
  }
}

/** Whether a change at root/path can change what folder f lists. */
function touches(f: Folder, root: unknown, path: unknown) {
  if (root !== f.root) return false
  const p = typeof path === 'string' ? path.replace(/^\/+|\/+$/g, '') : ''
  // The folder itself, or a folder above it, was made, moved or removed (a root-wide change has no path).
  if (!p || p === f.path || f.path.startsWith(`${p}/`)) return true
  if (!p.startsWith(`${f.path}/`)) return false
  const rest = p.slice(f.path.length + 1)
  // Something inside one of its folders: only that folder's size, which nothing here reads.
  if (rest.includes('/')) return false
  return !(TEMPORARY.test(rest) || f.ignore(rest))
}
