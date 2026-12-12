// The end of a log for the log viewer, read through HTTP range requests: a window from the end first, then only the
// bytes written since while following, and earlier bytes for Show more. Byte offsets are kept for the lines held, so
// each read asks for bytes not yet read.

import { t } from '../../i18n'

export type LogTail = {
  /** Whole lines, oldest first, without their line ends. */
  lines: string[]
  /** Each line's size in bytes in the file, line end included. */
  sizes: number[]
  /** The unfinished last line, shown after `lines` and read again with the next bytes. */
  partial: string
  /** The number of the first line, for keys that stay put as lines are added and dropped. */
  base: number
  /** Where `lines[0]` starts in the file. */
  first: number
  /** Where the next read starts: just after the last line end read. */
  end: number
  /** The byte just before `end`, which the next read checks to see the file is the same one; -1 when unknown. */
  lastByte: number
  /** Just after the last byte read. */
  size: number
  /** The file's size at the last read. */
  total: number
  /** Older lines were dropped at MAX_LINES. */
  cut: boolean
  /** `end` is inside a line whose start wasn't read, which the next bytes finish and which isn't shown. */
  skip: boolean
}

/** At most this many lines are kept, so a long log stays quick to render and search. */
export const MAX_LINES = 20000
/** Show more reads at most this much at a time. */
export const MORE_MAX = 4 * 1024 * 1024

const NL = 10
const decoder = new TextDecoder()

/** Lines in `bytes[from, to)`, which ends with a line end, and their sizes. */
function split(bytes: Uint8Array, from: number, to: number): { lines: string[]; sizes: number[] } {
  if (to <= from) return { lines: [], sizes: [] }
  const lines = decoder.decode(bytes.subarray(from, to - 1)).split('\n')
  const sizes: number[] = []
  let at = from
  for (let i = from; i < to; i++) {
    if (bytes[i] !== NL) continue
    sizes.push(i + 1 - at)
    at = i + 1
  }
  for (let i = 0; i < lines.length; i++) if (lines[i].endsWith('\r')) lines[i] = lines[i].slice(0, -1)
  return { lines, sizes }
}

/** Drops the oldest lines past MAX_LINES. */
function cap(tail: LogTail): LogTail {
  const over = tail.lines.length - MAX_LINES
  if (over <= 0) return tail
  let bytes = 0
  for (let i = 0; i < over; i++) bytes += tail.sizes[i]
  return { ...tail, lines: tail.lines.slice(over), sizes: tail.sizes.slice(over), base: tail.base + over, first: tail.first + bytes, cut: true }
}

/** The tail from bytes read at `start`; a read from the middle of the file drops its first, partial line. */
export function tailFrom(start: number, bytes: Uint8Array, total: number): LogTail {
  let head = 0
  let skip = false
  if (start > 0) {
    const nl = bytes.indexOf(NL)
    if (nl < 0) {
      skip = true
      head = bytes.length
    } else head = nl + 1
  }
  const stop = skip ? bytes.length : Math.max(head, bytes.lastIndexOf(NL) + 1)
  const { lines, sizes } = split(bytes, head, stop)
  return cap({
    lines,
    sizes,
    partial: skip ? '' : decoder.decode(bytes.subarray(stop)),
    base: 0,
    first: start + head,
    end: start + stop,
    lastByte: stop > 0 ? bytes[stop - 1] : -1,
    size: start + bytes.length,
    total: Math.max(total, start + bytes.length),
    cut: false,
    skip,
  })
}

/** The tail with the bytes read from `tail.end` on; the same object when nothing changed. */
export function appendTail(tail: LogTail, bytes: Uint8Array, total: number): LogTail {
  let head = 0
  let skip = tail.skip
  if (skip) {
    const nl = bytes.indexOf(NL)
    if (nl < 0) {
      if (!bytes.length && total === tail.total) return tail
      return { ...tail, first: tail.end + bytes.length, end: tail.end + bytes.length, lastByte: bytes.length ? bytes[bytes.length - 1] : tail.lastByte, size: tail.end + bytes.length, total: Math.max(total, tail.end + bytes.length) }
    }
    head = nl + 1
    skip = false
  }
  const stop = Math.max(head, bytes.lastIndexOf(NL) + 1)
  const partial = decoder.decode(bytes.subarray(stop))
  const size = tail.end + bytes.length
  const newTotal = Math.max(total, size)
  if (stop === 0 && partial === tail.partial && size === tail.size && newTotal === tail.total) return tail
  const added = split(bytes, head, stop)
  return cap({
    ...tail,
    lines: added.lines.length ? tail.lines.concat(added.lines) : tail.lines,
    sizes: added.sizes.length ? tail.sizes.concat(added.sizes) : tail.sizes,
    partial,
    first: tail.skip ? tail.end + head : tail.first,
    end: tail.end + stop,
    lastByte: stop > 0 ? bytes[stop - 1] : tail.lastByte,
    size,
    total: newTotal,
    skip,
  })
}

/** The tail with the bytes from `start` up to `tail.first` before it; they end with the line end before `tail.first`. */
export function prependTail(tail: LogTail, bytes: Uint8Array, start: number): LogTail {
  let head = 0
  if (start > 0) head = bytes.indexOf(NL) + 1
  const { lines, sizes } = split(bytes, head, bytes.length)
  if (!lines.length) return tail
  return cap({ ...tail, lines: lines.concat(tail.lines), sizes: sizes.concat(tail.sizes), base: tail.base - lines.length, first: start + head })
}

/** Older lines are left to read. */
export const hasMore = (tail: LogTail) => tail.first > 0 && !tail.cut && !tail.skip && tail.lines.length > 0

/** Bytes the shown lines take. */
export const shownBytes = (tail: LogTail) => tail.size - tail.first

// ---- reading ----

const total = (res: Response) => {
  const m = /\/(\d+)\s*$/.exec(res.headers.get('Content-Range') ?? '')
  return m ? Number(m[1]) : null
}

async function get(url: string, range?: string) {
  return fetch(url, range ? { headers: { Range: `bytes=${range}` }, cache: 'no-store' } : { cache: 'no-store' })
}

async function body(res: Response) {
  if (!res.ok) throw new Error(t('system.logs.read_failed', { status: res.status }))
  return new Uint8Array(await res.arrayBuffer())
}

/**
 * The last `window` bytes of a log of about `size` bytes (from the listing). A file shorter than that, as after a
 * rollover, answers 416 and is read from its real size, or whole when the answer doesn't say it.
 */
export async function readTail(url: string, size: number, window: number, tries = 2): Promise<LogTail> {
  const start = Math.max(0, size - window)
  const res = await get(url, start > 0 ? `${start}-` : undefined)
  if (res.status === 416) {
    const real = total(res)
    if (real != null && real < size && tries > 0) return readTail(url, real, window, tries - 1)
    return readTail(url, 0, window, 0)
  }
  const bytes = await body(res)
  const from = res.status === 206 ? start : 0
  return tailFrom(from, bytes, total(res) ?? from + bytes.length)
}

/**
 * What was written since the last read. The read starts one byte early to check the file is still the one read
 * before: a log rolled over and written again has another byte there, or is shorter, and is read again from its end.
 */
export async function readNew(url: string, tail: LogTail, window: number): Promise<LogTail> {
  if (tail.end === 0) return readTail(url, 0, window)
  const check = tail.lastByte >= 0
  const start = check ? tail.end - 1 : tail.end
  const res = await get(url, `${start}-`)
  if (res.status === 416) {
    const real = total(res)
    // Nothing new: the file ends where the last read did.
    if (!check && real === tail.end) return tail
    return readTail(url, real ?? 0, window)
  }
  const bytes = await body(res)
  // A server that ignores the range sends the whole file.
  if (res.status !== 206) return tailFrom(0, bytes, bytes.length)
  const size = start + bytes.length
  if (check && bytes[0] !== tail.lastByte) return readTail(url, size, window)
  return appendTail(tail, check ? bytes.subarray(1) : bytes, total(res) ?? size)
}

/** Earlier lines, so the tail covers the last `window` bytes, reading at most MORE_MAX at a time. */
export async function readEarlier(url: string, tail: LogTail, window: number): Promise<LogTail> {
  if (!hasMore(tail)) return tail
  const start = Math.max(0, tail.size - window, tail.first - MORE_MAX)
  if (start >= tail.first) return tail
  const res = await get(url, `${start}-${tail.first - 1}`)
  if (res.status === 206) {
    const bytes = await body(res)
    if (bytes.length === tail.first - start && bytes[bytes.length - 1] === NL) return prependTail(tail, bytes, start)
  }
  // The file changed under the view; read it again from its end.
  return readTail(url, total(res) ?? tail.total, window)
}
