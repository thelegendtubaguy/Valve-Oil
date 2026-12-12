import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// Requests Moonraker gets per visit to Home and Files, and per change (issue #489). A visit does what the screens'
// hooks do on mount: Home's recent files and print history (rootList, recentHistory) and each row's metadata
// (fetchMeta, which useFileMeta calls for a row on screen without current metadata).
vi.mock('./printer', async () => (await import('./test-moonraker')).printerMock)

type Files = typeof import('./files')
type History = typeof import('./history')
type Moon = typeof import('./test-moonraker')
let files: Files
let history: History
let m: Moon

type Job = import('./files').HistoryJob
const job = (job_id: string, filename: string, start_time: number, status = 'completed'): Job => ({ job_id, filename, start_time, status, end_time: start_time + 10, print_duration: 10, total_duration: 10, filament_used: 0 })

// The printer: files (path → modified), jobs, and files Moonraker has no metadata for.
let disk: Record<string, number>
let jobs: Job[]
let noMeta: Set<string>

const wait = (ms = 0) => vi.advanceTimersByTimeAsync(ms)

beforeEach(async () => {
  vi.useFakeTimers()
  vi.resetModules()
  m = await import('./test-moonraker')
  m.resetFake()
  files = await import('./files')
  history = await import('./history')
  disk = Object.fromEntries(Array.from({ length: 12 }, (_, i) => [`part${i}.gcode`, 1000 + i]))
  jobs = [job('2', 'part1.gcode', 5000), job('1', 'part2.gcode', 4000)]
  noMeta = new Set()
  m.fake.answer = (method, params) => {
    if (method === 'server.files.list') return Object.entries(disk).map(([path, modified]) => ({ path, modified, size: 10, permissions: 'rw' }))
    if (method === 'server.history.list') return { jobs: jobs.slice(0, Number(params.limit) || undefined) }
    if (method === 'server.files.metadata') {
      const f = String(params.filename)
      if (!(f in disk) || noMeta.has(f)) throw m.notFound(f)
      return { filename: f, modified: disk[f], size: 10, estimated_time: 60 }
    }
    if (method === 'server.files.get_directory') {
      const dir = String(params.path).replace(/^gcodes\/?/, '')
      const here = Object.entries(disk).filter(([p]) => (p.includes('/') ? p.slice(0, p.lastIndexOf('/')) : '') === dir)
      return { dirs: [], files: here.map(([p, modified]) => ({ filename: p.slice(p.lastIndexOf('/') + 1), modified, size: 10, permissions: 'rw', ...(params.extended ? { estimated_time: 60 } : {}) })), disk_usage: { total: 100, used: 50, free: 50 } }
    }
    return {}
  }
})

afterEach(() => {
  vi.useRealTimers()
})

/** Home on screen: its list and history retained, and metadata for its rows (up to 20). Returns the release. */
async function visitHome() {
  const release = [files.rootList('gcodes').retain(), history.recentHistory.retain()]
  await wait()
  const rows = (files.rootList('gcodes').get().value ?? []).slice(0, 20)
  const metas = Promise.all(rows.map((f) => files.fetchMeta(f.path)))
  await wait(10)
  await metas
  return () => release.forEach((r) => r())
}

const created = (path: string, modified: number) => {
  disk[path] = modified
  m.notify('notify_filelist_changed', { action: 'create_file', item: { root: 'gcodes', path, modified, size: 10, permissions: 'rw' } })
}

describe('Home and Files reads (issue #489)', () => {
  it('reads the file list, history, and row metadata once, and nothing on the next visit', async () => {
    ;(await visitHome())()
    expect(m.sent('server.files.list')).toHaveLength(1)
    expect(m.sent('server.history.list')).toHaveLength(1)
    expect(m.sent('server.files.metadata')).toHaveLength(12)
    m.fake.calls.length = 0
    ;(await visitHome())()
    ;(await visitHome())()
    expect(m.fake.calls).toHaveLength(0)
  })

  it('applies an upload to the kept list without reading the root, and asks only for the new file on the next visit', async () => {
    ;(await visitHome())()
    m.fake.calls.length = 0
    created('new.gcode', 9000)
    await wait(2000)
    expect(files.rootList('gcodes').get().value?.some((f) => f.path === 'new.gcode' && f.modified === 9000)).toBe(true)
    expect(m.sent('server.files.list')).toHaveLength(0)
    expect(await files.fetchMeta('new.gcode')).toMatchObject({ modified: 9000 })
    expect(await files.fetchMeta('part3.gcode')).toMatchObject({ modified: 1003 })
    expect(m.sent().map((c) => c.method)).toEqual(['server.files.metadata'])
  })

  it('reads again only the changed file when one is replaced, and drops deleted and moved files from the list', async () => {
    ;(await visitHome())()
    m.fake.calls.length = 0
    disk['part3.gcode'] = 7000
    m.notify('notify_filelist_changed', { action: 'modify_file', item: { root: 'gcodes', path: 'part3.gcode', modified: 7000, size: 10 } })
    m.notify('notify_filelist_changed', { action: 'delete_file', item: { root: 'gcodes', path: 'part4.gcode' } })
    m.notify('notify_filelist_changed', { action: 'move_file', item: { root: 'gcodes', path: 'sub/part5.gcode', modified: 1005, size: 10 }, source_item: { root: 'gcodes', path: 'part5.gcode' } })
    // A picture Moonraker writes for a file isn't in the gcodes list.
    m.notify('notify_filelist_changed', { action: 'create_file', item: { root: 'gcodes', path: '.thumbs/part3-300x300.png', modified: 7000, size: 10 } })
    const list = files.rootList('gcodes').get().value!.map((f) => f.path)
    expect(list).not.toContain('part4.gcode')
    expect(list).not.toContain('part5.gcode')
    expect(list).toContain('sub/part5.gcode')
    expect(list).not.toContain('.thumbs/part3-300x300.png')
    ;(await visitHome())()
    expect(m.sent().map((c) => [c.method, c.params.filename])).toEqual([
      ['server.files.metadata', 'part3.gcode'],
      ['server.files.metadata', 'sub/part5.gcode'],
    ])
  })

  it('reads the root again after a new folder, once per gap while on screen, and not at all off screen', async () => {
    const release = await visitHome()
    m.fake.calls.length = 0
    for (let i = 0; i < 5; i++) m.notify('notify_filelist_changed', { action: 'create_dir', item: { root: 'gcodes', path: `USB${i}` } })
    await wait(1500)
    // All five taken together, a second after the last read.
    expect(m.sent('server.files.list')).toHaveLength(1)
    release()
    m.fake.calls.length = 0
    m.notify('notify_filelist_changed', { action: 'create_dir', item: { root: 'gcodes', path: 'USB' } })
    await wait(5000)
    expect(m.sent('server.files.list')).toHaveLength(0)
    ;(await visitHome())()
    expect(m.sent('server.files.list')).toHaveLength(1)
  })

  it('applies a change that arrives while the root is being read to its answer', async () => {
    m.fake.answer = null
    const release = files.rootList('gcodes').retain()
    await wait()
    expect(m.sent('server.files.list')).toHaveLength(1)
    m.notify('notify_filelist_changed', { action: 'create_file', item: { root: 'gcodes', path: 'late.gcode', modified: 5, size: 1 } })
    m.sent('server.files.list')[0].resolve([{ path: 'a.gcode', modified: 1, size: 1 }])
    await wait(3000)
    expect(files.rootList('gcodes').get().value?.map((f) => f.path)).toEqual(['a.gcode', 'late.gcode'])
    expect(m.sent('server.files.list')).toHaveLength(1)
    release()
  })

  it('keeps print history current from the notification, with no request', async () => {
    ;(await visitHome())()
    m.fake.calls.length = 0
    const started = job('3', 'part7.gcode', 6000, 'in_progress')
    m.notify('notify_history_changed', { action: 'added', job: started })
    m.notify('notify_history_changed', { action: 'finished', job: { ...started, status: 'completed' } })
    const kept = history.recentHistory.get().value!
    expect(kept[0]).toMatchObject({ job_id: '3', status: 'completed', exists: true })
    expect(kept).toHaveLength(3)
    ;(await visitHome())()
    expect(m.fake.calls).toHaveLength(0)
  })

  it('reads history again for a change the notification does not carry, and after a power-loss discard', async () => {
    const release = await visitHome()
    m.fake.calls.length = 0
    m.notify('notify_history_changed', { action: 'something' })
    await wait(1500)
    expect(m.sent('server.history.list')).toHaveLength(1)
    history.historyChanged()
    await wait(1500)
    expect(m.sent('server.history.list')).toHaveLength(2)
    release()
  })

  it('after a reconnect reads the list and history once and confirms unchanged metadata from the list', async () => {
    ;(await visitHome())()
    m.fake.calls.length = 0
    disk['part0.gcode'] = 8000
    await wait(2000)
    m.reconnect()
    ;(await visitHome())()
    expect(m.sent('server.files.list')).toHaveLength(1)
    expect(m.sent('server.history.list')).toHaveLength(1)
    // Only the file that changed while the connection was down.
    expect(m.sent('server.files.metadata').map((c) => c.params.filename)).toEqual(['part0.gcode'])
  })

  it('keeps "no metadata" (404) until the next change in gcodes, and never keeps a failed request', async () => {
    noMeta.add('usb.gcode')
    disk['usb.gcode'] = 1
    expect(await files.fetchMeta('usb.gcode')).toBeNull()
    expect(await files.fetchMeta('usb.gcode')).toBeNull()
    expect(m.sent('server.files.metadata')).toHaveLength(1)
    created('other.gcode', 2)
    expect(await files.fetchMeta('usb.gcode')).toBeNull()
    expect(m.sent('server.files.metadata')).toHaveLength(2)
    // Two minutes on, asked again as Moonraker may have read it since.
    await wait(121_000)
    await files.fetchMeta('usb.gcode')
    expect(m.sent('server.files.metadata')).toHaveLength(3)

    m.fake.answer = () => {
      throw new Error('Not connected')
    }
    expect(await files.fetchMeta('part1.gcode')).toBeNull()
    expect(await files.fetchMeta('part1.gcode')).toBeNull()
    expect(m.sent('server.files.metadata').filter((c) => c.params.filename === 'part1.gcode')).toHaveLength(2)
  })

  it('keeps a folder until a change in it, and takes metadata from its listing', async () => {
    disk['sub/a.gcode'] = 10
    disk['other/b.gcode'] = 20
    // useDirectory's read, as the file browser opens gcodes/sub.
    const sub = files.folderRead('gcodes', 'sub', true)
    const release = sub.retain()
    await wait()
    expect(m.sent('server.files.get_directory')).toHaveLength(1)
    // Listed metadata is kept, so the info dialog and rows ask nothing.
    await files.fetchMeta('sub/a.gcode')
    expect(m.sent('server.files.metadata')).toHaveLength(0)
    m.notify('notify_filelist_changed', { action: 'create_file', item: { root: 'gcodes', path: 'other/c.gcode', modified: 30, size: 1 } })
    await wait(2000)
    expect(m.sent('server.files.get_directory')).toHaveLength(1)
    m.notify('notify_filelist_changed', { action: 'create_file', item: { root: 'gcodes', path: 'sub/c.gcode', modified: 30, size: 1 } })
    await wait(2000)
    expect(m.sent('server.files.get_directory')).toHaveLength(2)
    release()
  })

  it('gives the History screen its first page from the kept history', async () => {
    ;(await visitHome())()
    m.fake.calls.length = 0
    await history.loadHistory(100)
    expect(history.history.get()).toMatchObject({ loaded: true, allLoaded: true })
    expect(history.history.get().jobs.map((j) => j.job_id)).toEqual(['2', '1'])
    expect(m.fake.calls).toHaveLength(0)
  })
})
