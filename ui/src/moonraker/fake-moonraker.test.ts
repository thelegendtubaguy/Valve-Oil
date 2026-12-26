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
