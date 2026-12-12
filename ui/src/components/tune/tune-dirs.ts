// Tune's folder listings (Shake&Tune results, phase correction reports, bed soak runs). Every card that shows a
// folder shares one listing of it, so the tool rail, the result list and the live tab's results make one
// server.files.get_directory per folder rather than one each. A folder is read again only when Moonraker reports a
// change inside it, not on every change in its root (Klipper's saved variables, printer.cfg, another tool's
// results), at most once a second, and after a reconnect. A listing outlives the cards showing it, so switching
// Tune's tabs back and forth reads nothing until the folder changes.
import { useCallback, useMemo, useSyncExternalStore } from 'react'
import { client } from '../../state/printer'
import { useWithoutDeleted } from '../../state/files'
import { FolderCache, type FileChange } from './folder-cache'

export type { FolderFile } from './folder-cache'

type RawFile = { filename: string; modified: number; size: number }

export const folders = new FolderCache({
  list: async (root, path) => {
    const r = await client.call<{ files?: RawFile[] }>('server.files.get_directory', { path: `${root}/${path}`, extended: false })
    return (r.files ?? []).map((f) => ({ name: f.filename, path: `${path}/${f.filename}`, modified: f.modified, size: f.size }))
  },
  connected: () => client.state === 'open',
  now: () => Date.now(),
  setTimeout: (fn, ms) => setTimeout(fn, ms),
  clearTimeout: (id) => clearTimeout(id),
})

let wired = false
function wire() {
  if (wired) return
  wired = true
  client.on('notify_filelist_changed', (params) => folders.changed(params[0] as FileChange | undefined))
  client.onState((s) => {
    if (s === 'open') folders.reconnected()
  })
}

/**
 * A folder's files, shared with every other card showing it. `ignore` names files whose writes don't change what
 * the caller uses the listing for; it should be a stable function.
 */
export function useFolder(root: string, path: string, ignore?: (name: string) => boolean) {
  wire()
  const subscribe = useCallback((fn: () => void) => folders.subscribe(root, path, fn, ignore), [root, path, ignore])
  const state = useSyncExternalStore(subscribe, () => folders.get(root, path))
  const files = useWithoutDeleted(root, state.files)
  return useMemo(() => ({ files, loading: files == null }), [files])
}
