import { describe, expect, it } from 'vitest'
import { FolderCache, FOLDER_EVERY_MS, type FolderFile } from './folder-cache'

function setup() {
  const calls: string[] = []
  let clock = 0
  let connected = true
  const timers: { at: number; fn: () => void }[] = []
  const pending: (() => void)[] = []
  const cache = new FolderCache({
    list: (root, path) => {
      calls.push(`${root}/${path}`)
      return new Promise<FolderFile[]>((resolve) => pending.push(() => resolve([{ name: 'a.json', path: `${path}/a.json`, modified: calls.length, size: 1 }])))
    },
    connected: () => connected,
    now: () => clock,
    setTimeout: (fn, ms) => {
      timers.push({ at: clock + ms, fn })
      return timers.length as unknown as ReturnType<typeof setTimeout>
    },
    clearTimeout: (id) => {
      timers[(id as unknown as number) - 1] = { at: Infinity, fn: () => {} }
    },
  })
  const answer = async () => {
    while (pending.length) pending.shift()!()
    await new Promise((r) => setTimeout(r, 0))
  }
  const advance = async (ms: number) => {
    clock += ms
    for (const t of timers) if (t.at <= clock) (t.at = Infinity), t.fn()
    await answer()
  }
  return { cache, calls, answer, advance, setConnected: (c: boolean) => (connected = c) }
}

const change = (path: string, root = 'config') => ({ action: 'create_file', item: { root, path } })

describe('FolderCache', () => {
  it('lists a folder once however many cards watch it', async () => {
    const { cache, calls, answer } = setup()
    const offs = [0, 1, 2, 3, 4, 5].map(() => cache.subscribe('config', 'vo_shaketune/belts', () => {}))
    await answer()
    expect(calls).toEqual(['config/vo_shaketune/belts'])
    expect(cache.get('config', 'vo_shaketune/belts').files?.[0].name).toBe('a.json')
    offs.forEach((off) => off())
  })

  it('keeps a listing across remounts until the folder changes', async () => {
    const { cache, calls, answer, advance } = setup()
    let off = cache.subscribe('config', 'vo_bed_soak', () => {})
    await answer()
    off()
    off = cache.subscribe('config', 'vo_bed_soak', () => {})
    await answer()
    expect(calls.length).toBe(1)
    off()
    // A change while nothing shows the folder is read when a card shows it again.
    cache.changed(change('vo_bed_soak/run.jsonl'))
    await advance(FOLDER_EVERY_MS)
    expect(calls.length).toBe(1)
    off = cache.subscribe('config', 'vo_bed_soak', () => {})
    await answer()
    expect(calls.length).toBe(2)
    off()
  })

  it('reads a folder again only for changes inside it', async () => {
    const { cache, calls, answer, advance } = setup()
    const off = cache.subscribe('config', 'vo_shaketune/belts', () => {})
    await answer()
    cache.changed(change('saved_variables.cfg'))
    cache.changed(change('vo_shaketune/vibrations/x.json'))
    cache.changed(change('vo_shaketune/belts/x.json', 'gcodes'))
    cache.changed(change('vo_shaketune/belts/.x.json.tmp'))
    await advance(FOLDER_EVERY_MS)
    expect(calls.length).toBe(1)
    cache.changed(change('vo_shaketune/belts/new.json'))
    await advance(FOLDER_EVERY_MS)
    expect(calls.length).toBe(2)
    // The folder made or removed, or a folder above it.
    cache.changed({ action: 'delete_dir', item: { root: 'config', path: 'vo_shaketune' } })
    await advance(FOLDER_EVERY_MS)
    expect(calls.length).toBe(3)
    // A change that doesn't say where reads everything.
    cache.changed({})
    await advance(FOLDER_EVERY_MS)
    expect(calls.length).toBe(4)
    off()
  })

  it('takes a burst of changes together, at most once a second', async () => {
    const { cache, calls, answer, advance } = setup()
    const off = cache.subscribe('config', 'vo_phase_correction', () => {})
    await answer()
    await advance(FOLDER_EVERY_MS)
    cache.changed(change('vo_phase_correction/verify-1.json'))
    await answer()
    expect(calls.length).toBe(2)
    for (let i = 0; i < 10; i++) cache.changed(change(`vo_phase_correction/verify-${i}.json`))
    await advance(FOLDER_EVERY_MS / 2)
    expect(calls.length).toBe(2)
    await advance(FOLDER_EVERY_MS / 2)
    expect(calls.length).toBe(3)
    off()
  })

  it("skips the names a folder's cards ignore", async () => {
    const { cache, calls, answer, advance } = setup()
    const ignore = (name: string) => name === 'progress.json'
    const off = cache.subscribe('config', 'vo_phase_correction', () => {}, ignore)
    await answer()
    for (let i = 0; i < 20; i++) {
      cache.changed({ action: 'move_file', item: { root: 'config', path: 'vo_phase_correction/progress.json' }, source_item: { root: 'config', path: 'vo_phase_correction/.progress.json.tmp' } })
      await advance(FOLDER_EVERY_MS)
    }
    expect(calls.length).toBe(1)
    cache.changed(change('vo_phase_correction/profile.json'))
    await advance(FOLDER_EVERY_MS)
    expect(calls.length).toBe(2)
    off()
  })

  it('reads watched folders again after a reconnect, and waits for the connection', async () => {
    const { cache, calls, answer, setConnected } = setup()
    setConnected(false)
    const off = cache.subscribe('config', 'vo_bed_soak', () => {})
    await answer()
    expect(calls.length).toBe(0)
    setConnected(true)
    cache.reconnected()
    await answer()
    expect(calls.length).toBe(1)
    cache.reconnected()
    await answer()
    expect(calls.length).toBe(2)
    off()
  })

  it('tells watchers when a listing lands', async () => {
    const { cache, answer } = setup()
    let told = 0
    const off = cache.subscribe('config', 'x', () => told++)
    await answer()
    expect(told).toBe(1)
    off()
  })
})
