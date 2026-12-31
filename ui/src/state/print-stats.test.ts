import { describe, expect, it } from 'vitest'
import { filamentReach, localDay, parsePrintStats, PERIODS, printStats } from './print-stats'

const day = (date: string) => Date.parse(date) / 86_400_000
const TODAY = day('2026-12-29')
/** Statistics as vo-peers gives them, with an hour, 10 m, 30 g, and one finished print on each of the days. */
const answer = (printers: Record<string, number[]>, since = day('2024-01-01')) => ({
  printers: Object.entries(printers).map(([id, days]) => ({ id, since, days: days.map((d) => `${d},3600,10000,30000,1,0,3600`).join(';') })),
})
const stats = (days: number[], period: (typeof PERIODS)[number], since?: number) => printStats(parsePrintStats(answer({ a: days }, since)), ['a'], period, TODAY)

describe('parsePrintStats', () => {
  it('reads what is missing or wrong as absent', () => {
    const read = parsePrintStats({ printers: [{ id: 'a', since: 'x', days: '5,60,10,20,1,2,60;6,60;;x' }, { id: 'b' }, { days: '' }, null] })
    expect([...read]).toEqual([
      ['a', { since: null, days: [{ day: 5, seconds: 60, mm: 10, mg: 20, finished: 1, prints: 3, longest: 60 }] }],
      ['b', { since: null, days: [] }],
    ])
    expect(parsePrintStats('no').size).toBe(0)
  })
})

describe('printStats', () => {
  it.each(PERIODS)('counts the last %i days, today included, in the totals and the bars', (period) => {
    const first = TODAY - period + 1
    const { all, bars } = stats([first - 1, first, TODAY, TODAY + 2], period)
    expect(all).toEqual({ seconds: 7200, mm: 20_000, mg: 60_000, finished: 2, prints: 2, longest: 3600 })
    expect([bars[0].from, bars[0].seconds, bars.at(-1)?.to, bars.at(-1)?.seconds]).toEqual([first, 3600, TODAY, 3600])
    // No day is left out between two bars, and none is in both.
    bars.slice(1).forEach((bar, i) => expect(bar.from).toBe(bars[i].to + 1))
  })

  it("counts a day that has begun on the printer and not here as today", () => {
    expect(stats([TODAY + 1], 7).bars.at(-1)).toEqual({ from: TODAY, to: TODAY, seconds: 3600 })
  })

  it('has a bar for each day, each week ending today, or each month', () => {
    expect(PERIODS.map((period) => stats([], period).bars.length)).toEqual([7, 30, 9, 13, 26, 13])
    const weeks = stats([TODAY - 7, TODAY - 6, TODAY], 60).bars
    expect(weeks.slice(-2)).toEqual([
      { from: TODAY - 13, to: TODAY - 7, seconds: 3600 },
      { from: TODAY - 6, to: TODAY, seconds: 7200 },
    ])
    expect(weeks[0].to - weeks[0].from).toBe(3)
    const months = stats([day('2026-01-31'), day('2026-02-01'), day('2026-02-28')], 365).bars
    expect(months.slice(0, 3)).toEqual([
      { from: day('2025-12-30'), to: day('2025-12-31'), seconds: 0 },
      { from: day('2026-01-01'), to: day('2026-01-31'), seconds: 3600 },
      { from: day('2026-02-01'), to: day('2026-02-28'), seconds: 7200 },
    ])
  })

  it('says since when a history is known only where it begins inside the period', () => {
    const since = TODAY - 42
    expect(stats([], 90, since).printers.a.since).toBe(since)
    expect(stats([], 30, since).printers.a.since).toBeNull()
    expect(stats([], 7, TODAY - 6).printers.a.since).toBeNull()
    expect(stats([], 7, TODAY + 1).printers.a.since).toBeNull()
  })
})

it('takes the day from the browser’s own calendar', () => {
  expect(localDay(new Date(2026, 11, 29, 0, 5))).toBe(TODAY)
  expect(localDay(new Date(2026, 11, 29, 23, 55))).toBe(TODAY)
})

it('compares filament with the largest thing it covers once', () => {
  expect(filamentReach(329_999)).toBeNull()
  expect(filamentReach(330_000)).toEqual({ key: 'printers.stats.reach_eiffel', times: 1 })
  expect(filamentReach(2_736_999)?.key).toBe('printers.stats.reach_eiffel')
  expect(filamentReach(2_737_000)?.key).toBe('printers.stats.reach_bridge')
  expect(filamentReach(8_849_000)?.key).toBe('printers.stats.reach_everest')
  expect(filamentReach(84_390_000)).toEqual({ key: 'printers.stats.reach_marathon', times: 2 })
})
