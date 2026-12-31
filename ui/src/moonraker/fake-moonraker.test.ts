// The fake Moonraker (dev/fake-moonraker.mjs) answers file requests for each root as Moonraker does, run as the dev
// server runs it.
import { spawn, type ChildProcess } from 'node:child_process'
import { createServer } from 'node:net'
import { fileURLToPath } from 'node:url'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'

let fake: ChildProcess
let ws: WebSocket
let id = 0
const pending = new Map<number, (msg: { result?: unknown; error?: { code: number; message: string } }) => void>()

const call = (method: string, params: Record<string, unknown>) =>
  new Promise<{ result?: unknown; error?: { code: number; message: string } }>((resolve) => {
    pending.set(++id, resolve)
    ws.send(JSON.stringify({ jsonrpc: '2.0', id, method, params }))
  })

beforeAll(async () => {
  const port = await new Promise<number>((resolve) => {
    const s = createServer().listen(0, '127.0.0.1', () => {
      const { port } = s.address() as { port: number }
      s.close(() => resolve(port))
    })
  })
  fake = spawn(process.execPath, [fileURLToPath(new URL('../../dev/fake-moonraker.mjs', import.meta.url)), '--port', String(port), '--scenario', 'idle'], { stdio: ['ignore', 'pipe', 'inherit'] })
  await new Promise<void>((resolve) => fake.stdout!.on('data', (d: Buffer) => d.toString().includes('fake Moonraker') && resolve()))
  ws = new WebSocket(`ws://127.0.0.1:${port}/websocket`)
  ws.onmessage = (e) => {
    const msg = JSON.parse(String(e.data))
    pending.get(msg.id)?.(msg)
    pending.delete(msg.id)
  }
  await new Promise((resolve) => (ws.onopen = resolve))
}, 20000)

afterAll(() => {
  ws?.close()
  fake?.kill()
})

describe('the fake Moonraker’s file roots', () => {
  it('lists the logs root’s own files', async () => {
    const { result } = await call('server.files.list', { root: 'logs' })
    const paths = (result as { path: string; permissions: string }[]).map((f) => f.path)
    expect(paths).toContain('klippy.log')
    expect(paths.some((p) => p.endsWith('.gcode'))).toBe(false)
    expect((result as { permissions: string }[]).every((f) => f.permissions === 'r')).toBe(true)
  })

  it('answers a root that doesn’t exist with Moonraker’s errors', async () => {
    expect((await call('server.files.list', { root: 'nowhere' })).error).toEqual({ code: 400, message: 'Failed to build file list, invalid path: nowhere: None' })
    expect((await call('server.files.get_directory', { path: 'nowhere' })).error).toEqual({ code: 400, message: 'Invalid root path (nowhere)' })
    expect((await call('server.files.get_directory', { path: 'nowhere/sub' })).error).toEqual({ code: 400, message: 'Invalid root path (nowhere)' })
  })

  it('still lists the roots it has', async () => {
    const gcodes = (await call('server.files.get_directory', { path: 'gcodes' })).result as { root_info: { name: string } }
    expect(gcodes.root_info.name).toBe('gcodes')
    const logs = (await call('server.files.get_directory', { path: 'logs' })).result as { root_info: { name: string } }
    expect(logs.root_info.name).toBe('logs')
    expect((await call('server.files.list', { root: 'gcodes' })).result).not.toEqual([])
  })
})

it('leaves the objects’ outlines out of a subscription and not out of a query, as QIDI’s Moonraker does', async () => {
  await call('printer.gcode.script', { script: 'VO_SCENARIO NAME=printing' })
  const objects = async (method: string) => {
    const { result } = await call(method, { objects: { exclude_object: null } })
    return (result as { status: { exclude_object: { objects: { center: number[]; polygon?: number[][] }[] } } }).status.exclude_object.objects
  }
  const queried = await objects('printer.objects.query')
  expect(queried.length).toBeGreaterThan(0)
  expect(queried.every((o) => o.polygon!.length > 2)).toBe(true)
  expect(await objects('printer.objects.subscribe')).toEqual(queried.map(({ polygon: _, ...o }) => o))
  await call('printer.gcode.script', { script: 'VO_SCENARIO NAME=idle' })
})

it("models the Max 4's closed-loop X and Y drivers, measured with the motors off", async () => {
  const drivers = ['closed_loop x', 'closed_loop y']
  const read = async () => ((await call('printer.objects.query', { objects: Object.fromEntries(drivers.map((d) => [d, null])) })).result as { status: Record<string, Record<string, unknown>> }).status
  const history = async (params: Record<string, unknown>) => (await call('server.temperature_store', params)).result as Record<string, { temperatures: (number | null)[] }>
  expect((await read())['closed_loop x']).toMatchObject({ stepper_state: 'idle', temperature: 41, stored_faults: ['undervoltage'] })
  // Moonraker leaves monitors out unless asked.
  expect(Object.keys(await history({}))).not.toContain('closed_loop x')
  expect((await history({ include_monitors: true }))['closed_loop x'].temperatures).toHaveLength(1200)
  await call('printer.gcode.script', { script: 'VO_CLOSED_LOOP_STATE NAME=silent' })
  expect((await read())['closed_loop y']).toMatchObject({ temperature: null, stored_faults: null })
})

describe('the fake’s print queue', () => {
  type Entry = { id: string; file: string; copies: number; slots: Record<string, number | null>; missing: string[]; problem: string }
  type Queue = { entries: Entry[]; next: string | null; last: Entry | null; takes_over: Record<string, number[]>; saving: number | null; waiting: { id: string; file: string } | null }
  const queue = async () => ((await call('printer.objects.query', { objects: { vo_print_queue: null } })).result as { status: { vo_print_queue: Queue } }).status.vo_print_queue
  const setUp = async (name: string) => {
    await call('printer.print.cancel', {})
    await call('printer.gcode.script', { script: `VO_QUEUE NAME=${name}` })
    return queue()
  }
  const change = (params: Record<string, unknown>) => call('printer.vo_print_queue.change', params)
  const start = (params: Record<string, unknown>) => call('printer.vo_print_queue.start', params)

  it('starts one copy only when asked, and refuses a second answer in Klipper’s words', async () => {
    const { entries } = await setUp('queued')
    const clip = entries[1]
    expect(clip.copies).toBe(3)
    const answers = await Promise.all([start({ id: clip.id }), start({ id: clip.id })])
    expect(answers[0].result).toEqual({ waiting: false })
    expect(answers[1].error?.message).toBe('A print is already running.')
    const after = await queue()
    expect(after.entries.map((e) => [e.id, e.copies])).toEqual(entries.map((e) => [e.id, e.id === clip.id ? 2 : e.copies]))
    expect(after.last).toMatchObject({ id: 'last', file: clip.file, slots: clip.slots })
  })

  it('moves an entry to a place, and refuses one that is gone', async () => {
    const { entries } = await setUp('queued')
    await change({ action: 'move', id: entries[2].id, to: 0 })
    expect((await queue()).entries.map((e) => e.id)).toEqual([entries[2].id, entries[0].id, entries[1].id])
    expect((await change({ action: 'remove', id: 'gone' })).error?.message).toBe('That print is no longer in the queue.')
  })

  it('names the filament that is gone, and the first print that can start', async () => {
    const { entries, next } = await setUp('missing')
    expect(entries[0].missing).toEqual(['0'])
    expect(next).toBe(entries[1].id)
    expect((await start({ id: entries[0].id })).error?.message).toBe('Choose a slot for T0.')
  })

  it('has a backup take over once it is chosen', async () => {
    expect((await setUp('short')).takes_over[2]).toEqual([])
    await call('printer.gcode.script', { script: 'VO_BOX_BACKUPS SLOT=2 ORDER=7' })
    expect((await queue()).takes_over[2]).toEqual([7])
    expect((await setUp('short-backup')).takes_over[2]).toEqual([7])
  })

  it('waits for a timelapse, and starts at once without it', async () => {
    const { entries } = await setUp('video')
    expect((await start({ id: entries[0].id })).result).toEqual({ waiting: true })
    expect(await queue()).toMatchObject({ saving: 0, waiting: { id: entries[0].id, file: entries[0].file } })
    await call('printer.vo_print_queue.wait', { action: 'skip' })
    await expect.poll(async () => (await queue()).last?.file).toBe(entries[0].file)
    expect(await queue()).toMatchObject({ saving: null, waiting: null })
    await setUp('none')
  })

  it('keeps a schedule once another print has started, and queues it first at its time', async () => {
    await setUp('queued')
    await call('printer.gcode.script', { script: `VO_PRINT_SCHEDULE FILE=spool_holder.gcode AT=${Math.ceil(Date.now() / 1000) + 1} SLOTS=0:1` })
    await start({ file: 'wall_hook.gcode', slots: { 0: 0 } })
    const schedule = async () => ((await call('printer.objects.query', { objects: { vo_print_schedule: null } })).result as { status: { vo_print_schedule: { file: string; joins_queue: boolean } } }).status.vo_print_schedule
    expect(await schedule()).toMatchObject({ file: 'spool_holder.gcode', joins_queue: true })
    await expect.poll(async () => (await queue()).entries[0].file, { timeout: 4000 }).toBe('spool_holder.gcode')
    expect((await schedule()).file).toBe('')
    expect((await queue()).last?.file).toBe('wall_hook.gcode')
    await setUp('none')
  })
})
