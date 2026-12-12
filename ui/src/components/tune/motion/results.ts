// Shake&Tune's saved results for Motion: each tool's folder in config/vo_shaketune/, its results newest first, and
// the newest one read for the tool rail. A result file never changes once written, so a read is kept by its path, and
// the browser may keep the file too.
import { useEffect, useMemo, useState } from 'react'
import { client } from '../../../state/printer'
import { useFolder } from '../tune-dirs'
import { parseResult, resultEntries, resultTool, SHAKETUNE_ROOT, shakeTuneFolder, type ResultEntry, type ShakeTuneResult, type ShakeTuneTool } from '../shaketune'
import { t } from '../../../i18n'

/**
 * Reads kept by path, the most recently used last, up to `size` of them. A parsed vibrations result holds about a
 * megabyte, so a tab that browses many results keeps only the last few; one dropped is read again when opened.
 */
export class PathCache<T> {
  private map = new Map<string, Promise<T>>()

  constructor(
    private read: (path: string) => Promise<T>,
    readonly size = 6,
  ) {}

  get(path: string): Promise<T> {
    let p = this.map.get(path)
    if (p) {
      this.map.delete(path)
      this.map.set(path, p)
      return p
    }
    p = this.read(path)
    this.map.set(path, p)
    p.catch(() => {
      if (this.map.get(path) === p) this.map.delete(path)
    })
    while (this.map.size > this.size) this.map.delete(this.map.keys().next().value!)
    return p
  }

  delete(path: string) {
    this.map.delete(path)
  }

  /** Forgets the reads under `folder` whose files are no longer listed in it. */
  keepOnly(folder: string, paths: ReadonlySet<string>) {
    for (const path of [...this.map.keys()]) if (path.startsWith(`${folder}/`) && !paths.has(path)) this.map.delete(path)
  }

  has(path: string) {
    return this.map.has(path)
  }
}

const cache = new PathCache<ShakeTuneResult>(async (path) => {
  // A result's name is its time, so the file never changes; the browser's own cache may answer.
  const r = await fetch(client.fileUrl(SHAKETUNE_ROOT, path))
  if (!r.ok) throw new Error(t('tune.shaketune.read_failed', { status: r.status }))
  const parsed = parseResult(await r.json(), resultTool(path) ?? undefined)
  if (!parsed) throw new Error(t('tune.shaketune.not_a_result'))
  return parsed
})

export const readResult = (path: string): Promise<ShakeTuneResult> => cache.get(path)

/** Deletes a result through Moonraker's server.files.delete_file. */
export const deleteResult = (path: string) => {
  cache.delete(path)
  return client.call('server.files.delete_file', { path: `${SHAKETUNE_ROOT}/${path}` })
}

export const resultUrl = (path: string) => client.fileUrl(SHAKETUNE_ROOT, path)

/** A tool's results, newest first, from the folder listing every card showing the tool shares. */
export function useResults(tool: ShakeTuneTool) {
  const folder = shakeTuneFolder(tool)
  const { files, loading } = useFolder(SHAKETUNE_ROOT, folder)
  const entries = useMemo<ResultEntry[]>(() => resultEntries(tool, (files ?? []).map((f) => ({ filename: f.name, modified: f.modified }))), [tool, files])
  useEffect(() => {
    if (files) cache.keepOnly(folder, new Set(files.map((f) => f.path)))
  }, [folder, files])
  return { entries, loading }
}

/** A result read from its path; null while it loads or when it can't be read. */
export function useResult(path: string | null | undefined) {
  const [state, setState] = useState<{ path: string; result: ShakeTuneResult | null; error: string | null } | null>(null)
  useEffect(() => {
    if (!path) return
    let live = true
    readResult(path).then(
      (result) => live && setState({ path, result, error: null }),
      (e: Error) => live && setState({ path, result: null, error: e.message }),
    )
    return () => {
      live = false
    }
  }, [path])
  return path && state?.path === path ? state : null
}

/** A run's results read from their paths, in order; null while they load. */
export function useRunResults(paths: string[]) {
  const key = paths.join('\n')
  const [state, setState] = useState<{ key: string; results: (ShakeTuneResult | null)[]; error: string | null } | null>(null)
  useEffect(() => {
    if (!key) return
    let live = true
    Promise.all(key.split('\n').map(readResult)).then(
      (results) => live && setState({ key, results, error: null }),
      (e: Error) => live && setState({ key, results: [], error: e.message }),
    )
    return () => {
      live = false
    }
  }, [key])
  return state?.key === key ? state : null
}
