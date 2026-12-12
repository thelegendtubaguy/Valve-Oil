// Printer state's console lines and command help, as the console reads them.
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

type Call = { method: string; resolve: (v: unknown) => void }
const fake = vi.hoisted(() => ({ calls: [] as Call[], onState: null as ((s: string) => void) | null }))

vi.mock('../../moonraker/client', () => ({
  resolveMoonrakerOrigin: () => 'http://printer.test',
  MoonrakerClient: class {
    call(method: string) {
      return new Promise((resolve) => fake.calls.push({ method, resolve }))
    }
    on() {}
    onState(fn: (s: string) => void) {
      fake.onState = fn
    }
    connect() {}
  },
}))

async function load() {
  vi.resetModules()
  fake.calls.length = 0
  vi.stubGlobal('__APP_VERSION__', 'test')
  vi.stubGlobal('requestAnimationFrame', (fn: () => void) => setTimeout(fn, 0))
  return import('../../state/printer')
}
async function answer(method: string, value: unknown) {
  const i = fake.calls.findIndex((c) => c.method === method)
  if (i < 0) throw new Error(`no pending ${method}`)
  fake.calls.splice(i, 1)[0].resolve(value)
  await vi.advanceTimersByTimeAsync(0)
}

beforeEach(() => vi.useFakeTimers())
afterEach(() => {
  vi.clearAllTimers()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('records a burst of replies with one update, before a command sent after them', async () => {
  const { printer, queueConsole, pushConsole } = await load()
  const updates = vi.fn()
  printer.subscribe(updates)
  for (let i = 0; i < 20; i++) queueConsole(`line ${i}`, 'response')
  expect(updates).not.toHaveBeenCalled()
  vi.advanceTimersByTime(16)
  expect(updates).toHaveBeenCalledOnce()
  queueConsole('reply', 'response')
  pushConsole('G28', 'command')
  expect(updates).toHaveBeenCalledTimes(2)
  expect(printer.get().console.slice(-2).map((l) => l.text)).toEqual(['reply', 'G28'])
  expect(printer.get().console.length).toBe(22)
})

it('drops waiting replies when the history replaces the lines', async () => {
  const { printer, queueConsole, replaceConsoleHistory } = await load()
  queueConsole('in the history', 'response')
  replaceConsoleHistory([{ message: 'in the history', time: 1, type: 'response' }])
  vi.advanceTimersByTime(16)
  expect(printer.get().console.map((l) => l.text)).toEqual(['in the history'])
})

it('keeps each command help from the command list Klipper sends once per start', async () => {
  const { printer, startPrinterConnection } = await load()
  startPrinterConnection()
  fake.onState?.('open')
  await answer('server.info', { klippy_state: 'ready', components: [], registered_directories: [], warnings: [] })
  await answer('printer.objects.list', { objects: ['gcode'] })
  await answer('printer.objects.subscribe', { status: {} })
  await answer('printer.objects.query', { status: { gcode: { commands: { G28: { help: 'Home' }, m104: {} } }, configfile: { settings: {} } } })
  expect(printer.get().commands).toEqual(['G28', 'M104'])
  expect(printer.get().commandHelp).toEqual({ G28: 'Home' })
  expect(fake.calls.some((c) => c.method === 'printer.gcode.help')).toBe(false)
})
