import { describe, expect, it, vi } from 'vitest'
import { wantedBedSoakRunPaths } from '../../qidi/vo-bed-soak'

vi.mock('../../state/printer', () => ({ client: {}, printer: {}, useObject: () => ({}) }))
vi.mock('./tune-dirs', () => ({ folders: {}, useFolder: () => ({ files: null }) }))
vi.mock('./BedSoakSetup', () => ({}))
vi.mock('./BedSoakRun', () => ({}))
vi.mock('./BedSoakPastRuns', () => ({}))
vi.mock('../ui', () => ({}))
vi.mock('../toast', () => ({}))
vi.mock('./HelpTip', () => ({}))

const { createRunLoader, loadRunBatches } = await import('./BedSoakCard')

const file = (filename: string, modified = 1) => ({ filename, modified })

describe('bed soak run selection', () => {
  it('keeps only the newest run for each target pair until Past runs opens', () => {
    const files = [
      file('20261201-100000-bed100-chamber45.jsonl'),
      file('20261202-100000-bed100-chamber45.jsonl'),
      file('20261203-100000-bed80.jsonl'),
    ]
    expect(wantedBedSoakRunPaths(files, false, '')).toEqual([
      'vo_bed_soak/20261203-100000-bed80.jsonl',
      'vo_bed_soak/20261202-100000-bed100-chamber45.jsonl',
    ])
    expect(wantedBedSoakRunPaths(files, true, '')).toEqual([
      'vo_bed_soak/20261203-100000-bed80.jsonl',
      'vo_bed_soak/20261202-100000-bed100-chamber45.jsonl',
      'vo_bed_soak/20261201-100000-bed100-chamber45.jsonl',
    ])
  })

  it('prioritizes an active run before it appears in the directory listing', () => {
    expect(wantedBedSoakRunPaths([], false, 'vo_bed_soak/live.jsonl')).toEqual(['vo_bed_soak/live.jsonl'])
  })

  it('loads the archive in bounded batches', async () => {
    let active = 0
    let most = 0
    const loaded: string[] = []
    await loadRunBatches(Array.from({ length: 10 }, (_, i) => file(`${i}.jsonl`)), async (item) => {
      active += 1
      most = Math.max(most, active)
      await new Promise((resolve) => setTimeout(resolve, 1))
      loaded.push(item.filename)
      active -= 1
    })
    expect(most).toBe(4)
    expect(loaded).toHaveLength(10)
  })

  it('uses the newest modification and live mode after an overlapping read', async () => {
    let finishFirst!: (run: null) => void
    const first = new Promise<null>((resolve) => {
      finishFirst = resolve
    })
    const reads: { path: string; live: boolean }[] = []
    const kept = new Map()
    let count = 0
    const load = createRunLoader(
      async (path, live) => {
        reads.push({ path, live })
        return count++ === 0 ? first : null
      },
      (path, run) => kept.set(path, run),
    )

    const old = load('vo_bed_soak/run.jsonl', 1, false)
    await Promise.resolve()
    await load('vo_bed_soak/run.jsonl', 2, true)
    finishFirst(null)
    await old

    expect(reads).toEqual([
      { path: 'vo_bed_soak/run.jsonl', live: false },
      { path: 'vo_bed_soak/run.jsonl', live: true },
    ])
    expect(kept.get('vo_bed_soak/run.jsonl')?.modified).toBe(2)
  })
})
