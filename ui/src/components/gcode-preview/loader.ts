import { useEffect } from 'react'
import { createStore, useStore } from '../../lib/store'
import { text } from '../../lib/json'
import { useGcodesFile, type FileMeta } from '../../state/files'
import { plateCount } from '../../state/plates'
import { client, usePrinter } from '../../state/printer'
import type { ParsedGcode } from './types'
import type { ParseGcodeWorkerRequestMessage, ParseGcodeWorkerResponseMessage } from '../../workers/parseGcode.worker'
import type { PreviewErrorCode } from '../../workers/preview-error'
import { t } from '../../i18n'

// Parsed files, shared by the preview screen and Home's live preview so moving between them doesn't download and
// parse a file again. Fluidd holds one file; two are kept here so the printing file and another being looked at can
// both stay loaded. Each parse runs in its own worker and can be cancelled.

export type PreviewFile = {
  path: string
  /** The file's modified time when it was loaded, so a re-uploaded file loads again. */
  modified: number
  /** The plate shown of a 3MF with several, null for its first. */
  plate: string | null
  size: number
  /** `large`: the G-code inside a 3MF is above the size the load was allowed, so it waits for a tap. */
  phase: 'download' | 'parse' | 'ready' | 'error' | 'cancelled' | 'large'
  /** Bytes downloaded of a 3MF, which arrives whole before its G-code is read. */
  received: number
  /** Position reached in the file, in bytes of `size`. */
  parsed: number
  /** The G-code's size, once known to be above the load's limit. */
  gcodeSize?: number
  data: ParsedGcode | null
  error: string | null
  /** What went wrong, when the worker knows: preview.errors.<code>, with its values. */
  errorCode?: PreviewErrorCode
  errorVars?: Record<string, string | number>
}

/** The device's memory in GB as the browser tells it (Chrome, up to 8), else a guess: a phone or tablet 2, else 8. */
function deviceMemoryGb(): number {
  if (typeof navigator === 'undefined') return 8
  const reported = (navigator as Navigator & { deviceMemory?: number }).deviceMemory
  if (typeof reported === 'number' && reported > 0) return reported
  return typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches ? 2 : 8
}

/**
 * Files above this many bytes wait for a tap before the preview screen loads them. Parsing holds about one and a
 * half times the file in memory at its peak and keeps three quarters of it, so a big file can crash a phone's tab.
 */
export function askAboveBytes(): number {
  const gb = deviceMemoryGb()
  return (gb >= 8 ? 200 : gb >= 4 ? 100 : 50) * 1024 * 1024
}

// Two files stay loaded (the printing one and another looked at), one on a device with little memory.
const keep = () => (deviceMemoryGb() >= 4 ? 2 : 1)
const files = createStore<PreviewFile[]>([])
const workers = new Map<string, Worker>()

function update(path: string, patch: Partial<PreviewFile>) {
  files.set((all) => all.map((f) => (f.path === path ? { ...f, ...patch } : f)))
}

function stop(path: string) {
  workers.get(path)?.terminate()
  workers.delete(path)
}

/**
 * Downloads and parses a file in a worker, replacing an earlier load of the same path. With `askAbove`, G-code larger
 * than that many bytes, as a 3MF's can be well beyond its download, stops as `large` before it's parsed.
 */
export function loadGcode(path: string, size: number, modified: number, askAbove?: number, plate = files.get().find((f) => f.path === path)?.plate ?? null) {
  stop(path)
  const entry: PreviewFile = { path, modified, plate, size, phase: /\.3mf$/i.test(path) ? 'download' : 'parse', received: 0, parsed: 0, data: null, error: null }
  files.set((all) => {
    const rest = all.filter((f) => f.path !== path)
    // Drop the oldest beyond the number kept, along with any parse still running for it.
    const n = keep()
    for (const old of rest.slice(n - 1)) stop(old.path)
    return [entry, ...rest.slice(0, n - 1)]
  })

  const worker = new Worker(new URL('../../workers/parseGcode.worker.ts', import.meta.url), { type: 'module' })
  workers.set(path, worker)
  // Parse progress comes a hundred times a file; a few updates a second are shown.
  let shown = 0
  worker.onmessage = (event: MessageEvent<ParseGcodeWorkerResponseMessage>) => {
    if (workers.get(path) !== worker) return
    const m = event.data
    // The worker reports the served size first; progress is measured against it.
    if (m.action === 'download') update(path, { received: m.received, size: m.total || size })
    else if (m.action === 'large') {
      stop(path)
      update(path, { phase: 'large', gcodeSize: m.size })
    }
    else if (m.action === 'progress') {
      const now = performance.now()
      if (now - shown < 100 && shown) return
      shown = now
      update(path, { phase: 'parse', parsed: m.filePosition })
    }
    else if (m.action === 'result') {
      stop(path)
      const { action: _, ...data } = m
      files.set((all) => all.map((f) => (f.path === path ? { ...f, phase: 'ready', data, parsed: f.size } : f)))
    } else if (m.action === 'error') {
      stop(path)
      update(path, { phase: 'error', error: m.error || t('preview.load.failed_detail'), errorCode: m.code, errorVars: m.vars })
    }
  }
  worker.onerror = (e) => {
    stop(path)
    update(path, { phase: 'error', error: e.message || t('preview.load.failed_detail') })
  }
  // The modified time in the URL lets the browser keep the file. A reload or another tab takes it from the browser's
  // cache rather than Moonraker, and a file uploaded again under the same name is a new URL.
  const message: ParseGcodeWorkerRequestMessage = { action: 'parse', url: `${client.fileUrl('gcodes', path)}?v=${modified}`, fileSize: size, askAbove, plate }
  worker.postMessage(message)
}

/** Stops a running parse. The file stays cancelled, rather than loading again by itself, until loaded by hand. */
export function cancelGcode(path: string) {
  stop(path)
  update(path, { phase: 'cancelled', data: null })
}

/** The loaded (or loading) state of one file. */
export function usePreviewFile(path: string | null): PreviewFile | null {
  return useStore(files, (all) => (path ? (all.find((f) => f.path === path) ?? null) : null))
}

/**
 * Loads `path` when it isn't loaded yet or has changed since (`modified` from Moonraker's metadata), while `enabled`.
 * A failed or cancelled load stays so until loaded again by hand. G-code above `askAbove` bytes waits for a tap, unless
 * a later caller allows that size.
 */
/** Whether the operator asked to load `path`: the answer is kept with the path it was for, so another file asks again. */
export const askedToLoad = (askedFor: string | null, path: string | null) => path != null && askedFor === path

export function useAutoLoad(path: string | null, size: number | undefined, modified: number | undefined, enabled = true, askAbove?: number, plate: string | null = null) {
  const file = usePreviewFile(path)
  useEffect(() => {
    if (!enabled || !path || size == null || modified == null) return
    const allowedNow = file?.phase === 'large' && (askAbove == null || (file.gcodeSize ?? Infinity) <= askAbove)
    if (file && file.modified === modified && file.plate === plate && !allowedNow) return
    loadGcode(path, size, modified, askAbove, plate)
  }, [enabled, path, size, modified, file, askAbove, plate])
}

/** The plate the preview shows of a file with several: the one Klipper prints or printed last from it, else the first. */
export function usePreviewPlate(path: string | null, meta: FileMeta | null | undefined): string | null {
  const [filename, plate] = usePrinter((s) => [text(s.status.print_stats?.filename), text(s.status.print_stats?.plateindex)] as const)
  const loaded = useGcodesFile(filename)
  return path && plate && loaded === path && plateCount(meta) > 1 ? plate : null
}
