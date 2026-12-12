import { describe, expect, it, vi } from 'vitest'

// The card's module only; its screen parts aren't needed to test which runs it reads.
vi.mock('../../state/printer', () => ({ client: {}, printer: {}, useObject: () => ({}) }))
vi.mock('./tune-dirs', () => ({ folders: {}, useFolder: () => ({ files: null }) }))
vi.mock('./BedSoakSetup', () => ({}))
vi.mock('./BedSoakRun', () => ({}))
vi.mock('./BedSoakPastRuns', () => ({}))
vi.mock('../ui', () => ({}))
vi.mock('../toast', () => ({}))
vi.mock('./HelpTip', () => ({}))

const { pruneRuns, runsToRead } = await import('./BedSoakCard')
type Kept = Parameters<typeof pruneRuns>[0]

const run = null
const file = (filename: string, modified: number) => ({ filename, modified })

describe('bed soak run cache', () => {
  it('reads only runs that are new or changed since they were kept', () => {
    const kept: Kept = new Map([
      ['vo_bed_soak/a.jsonl', { modified: 10, run }],
      ['vo_bed_soak/b.jsonl', { modified: 20, run }],
    ])
    const files = [file('a.jsonl', 10), file('b.jsonl', 21), file('c.jsonl', 30)]
    expect(runsToRead(files, kept, null).map((f) => f.filename)).toEqual(['b.jsonl', 'c.jsonl'])
  })

  it('leaves the run being written to the live reads', () => {
    const kept: Kept = new Map()
    const files = [file('a.jsonl', 10), file('live.jsonl', 99)]
    expect(runsToRead(files, kept, 'vo_bed_soak/live.jsonl').map((f) => f.filename)).toEqual(['a.jsonl'])
    // Once it ends, a live read kept with an unknown listing time is read again.
    kept.set('vo_bed_soak/live.jsonl', { modified: NaN, run })
    expect(runsToRead(files, kept, null).map((f) => f.filename)).toEqual(['a.jsonl', 'live.jsonl'])
  })

  it('forgets deleted runs but not the one being written', () => {
    const kept: Kept = new Map([
      ['vo_bed_soak/a.jsonl', { modified: 10, run }],
      ['vo_bed_soak/gone.jsonl', { modified: 5, run }],
      ['vo_bed_soak/live.jsonl', { modified: NaN, run }],
    ])
    pruneRuns(kept, [file('a.jsonl', 10)], 'vo_bed_soak/live.jsonl')
    expect([...kept.keys()]).toEqual(['vo_bed_soak/a.jsonl', 'vo_bed_soak/live.jsonl'])
  })
})
