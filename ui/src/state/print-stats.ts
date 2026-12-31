// The print statistics of the paired printers. Each printer gives its own totals by day, and the first one has them
// all (GET /vo-peers/api/v1/stats). What a period shows is added up here, so picking another one asks nothing.
import { num, optionalText, record, records, text } from '../lib/json'

/** Days are counted from 1970-01-01, in the calendar of the printer that gave them. */
export const DAY_MS = 86_400_000
export const PERIODS = [7, 30, 60, 90, 180, 365] as const
type Period = (typeof PERIODS)[number]

type Sums = {
  seconds: number
  mm: number
  mg: number
  finished: number
  /** Every print that ended, finished or not. */
  prints: number
  /** The longest print's seconds. */
  longest: number
}
type History = { since: number | null; days: (Sums & { day: number })[] }
type Histories = Map<string, History>
/** `to` is the bar's last day. */
export type Bar = { from: number; to: number; seconds: number }

export const parsePrintStats = (value: unknown): Histories =>
  new Map(
    records(record(value).printers)
      .filter((p) => optionalText(p.id))
      .map((p) => {
        const days = text(p.days).split(';').flatMap((row) => {
          const [day, seconds, mm, mg, finished, other, longest] = row.split(',').map(Number)
          return Number.isFinite(longest) ? [{ day, seconds, mm, mg, finished, prints: finished + other, longest }] : []
        })
        return [text(p.id), { since: num(p.since), days }]
      }),
  )

const sum = (days: Sums[]): Sums =>
  days.reduce(
    (a, d) => ({ seconds: a.seconds + d.seconds, mm: a.mm + d.mm, mg: a.mg + d.mg, finished: a.finished + d.finished, prints: a.prints + d.prints, longest: Math.max(a.longest, d.longest) }),
    { seconds: 0, mm: 0, mg: 0, finished: 0, prints: 0, longest: 0 },
  )

/** Today's date in this browser, as a day since 1970. */
export function localDay(now = new Date()) {
  return Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()) / DAY_MS
}

/**
 * The last `period` days up to `today` for the printers `ids`. One without statistics is missing from `printers`, and
 * `since` is the day a printer's history begins when that's inside the period. The first bar can be a part of its week
 * or month, as the bars add up to the period.
 */
export function printStats(histories: Histories, ids: string[], period: Period, today: number) {
  const first = today - period + 1
  const printers: Record<string, Sums & { since: number | null }> = {}
  const all = ids.flatMap((id) => {
    const history = histories.get(id)
    if (!history) return []
    const { since } = history
    // A printer whose calendar is ahead of this browser's can be a day further.
    const days = history.days.filter((d) => d.day >= first && d.day <= today + 1).map((d) => ({ ...d, day: Math.min(d.day, today) }))
    printers[id] = { ...sum(days), since: since != null && since > first && since <= today ? since : null }
    return days
  })
  const bars: Bar[] = []
  for (let to = today; to >= first; to = bars[0].from - 1) {
    const start = period <= 30 ? to : period < 365 ? to - 6 : to + 1 - new Date(to * DAY_MS).getUTCDate()
    const from = Math.max(first, start)
    bars.unshift({ from, to, seconds: sum(all.filter((d) => d.day >= from && d.day <= to)).seconds })
  }
  return { printers, all: sum(all), bars }
}

const REACHES = [
  { key: 'printers.stats.reach_marathon', metres: 42195 },
  { key: 'printers.stats.reach_everest', metres: 8849 },
  { key: 'printers.stats.reach_bridge', metres: 2737 },
  { key: 'printers.stats.reach_eiffel', metres: 330 },
] as const

/** The largest thing that much filament is at least as long as, and how many times, or null when it's shorter than all. */
export function filamentReach(mm: number) {
  const reach = REACHES.find((r) => mm >= r.metres * 1000)
  return reach ? { key: reach.key, times: mm / 1000 / reach.metres } : null
}
