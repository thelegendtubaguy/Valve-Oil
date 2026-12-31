// How often each screen asks Valve Oil's status service, counted on a page with fake timers.
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { stubPage } from './test-page'

const clock = { hours: 24, follows_zone: true, country: 'DE', zone_hours: 24 }

function statusBody(extra: Record<string, unknown> = {}) {
  return {
    schema: 1,
    updated_at: '2026-12-10T10:00:00Z',
    release: { installed: '26.12.06.1' },
    printer: { id: 'max4', name: 'QIDI Max 4', firmware: '01.01.07.01', target_firmware: '01.01.07.01' },
    auto_update: { enabled: true, scheduled: true },
    check: { at: '2026-12-10T10:00:00Z', result: 'ok', message: '', next_at: null },
    pending: [],
    boards: [],
    run: null,
    job: null,
    busy: false,
    printer_busy: false,
    update_now: { allowed: true, blocked_by: [] },
    clock,
    ...extra,
  }
}

async function page(options: { clock404?: boolean; clockDown?: boolean } = {}) {
  const listeners: Record<string, (() => void)[]> = {}
  const doc = {
    hidden: false,
    addEventListener: (type: string, fn: () => void) => void (listeners[type] ??= []).push(fn),
    removeEventListener: (type: string, fn: () => void) => void (listeners[type] = (listeners[type] ?? []).filter((f) => f !== fn)),
  }
  const asked: string[] = []
  stubPage(
    vi.fn().mockImplementation(async (url: string, init: RequestInit) => {
      const path = new URL(url).pathname.replace('/vo-status/api', '')
      asked.push(`${init.method ?? 'GET'} ${path}`)
      if (path === '/clock' && options.clock404) return new Response('{"error":"not found"}', { status: 404, headers: { 'Content-Type': 'application/json' } })
      if (path === '/clock' && options.clockDown) return new Response('<html>502 Bad Gateway</html>', { status: 502, headers: { 'Content-Type': 'text/html' } })
      const body = path === '/clock' ? { clock } : statusBody()
      return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
    }),
    { document: doc },
  )
  const { printer } = await import('./printer')
  printer.set((s) => ({ ...s, conn: 'open', klippy: 'ready', status: { print_stats: { state: 'standby' } } }))
  const vo = await import('./valve-oil')
  const count = (what: string) => asked.filter((a) => a === what).length
  const setHidden = (hidden: boolean) => {
    doc.hidden = hidden
    listeners.visibilitychange?.forEach((fn) => fn())
  }
  return { vo, printer, asked, count, setHidden }
}

beforeEach(() => vi.useFakeTimers())
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('reads the status once for Settings and About, and polls only screens that show live state', async () => {
  const p = await page()
  p.vo.startValveOilStatus()
  await vi.advanceTimersByTimeAsync(0)
  expect(p.count('GET /status')).toBe(1)

  // Settings opens 20 s later: its Valve Oil row reads once, then nothing for the next ten minutes.
  await vi.advanceTimersByTimeAsync(20_000)
  p.vo.readValveOilOnce()
  await vi.advanceTimersByTimeAsync(600_000)
  expect(p.count('GET /status')).toBe(2)

  // Opening About right after doesn't ask again.
  p.vo.readValveOilOnce()
  await vi.advanceTimersByTimeAsync(0)
  expect(p.count('GET /status')).toBe(3)
  p.vo.readValveOilOnce()
  await vi.advanceTimersByTimeAsync(0)
  expect(p.count('GET /status')).toBe(3)
})

it('polls Settings → Touchscreen every 30 s and when a print starts or ends, the Updates screen every 10 s', async () => {
  const p = await page()
  p.vo.startValveOilStatus()
  await vi.advanceTimersByTimeAsync(0)
  const stopSwitches = p.vo.watchValveOil('switches')
  await vi.advanceTimersByTimeAsync(0)
  const start = p.count('GET /status')
  await vi.advanceTimersByTimeAsync(60_000)
  expect(p.count('GET /status') - start).toBe(2)

  // A print starts: the switch is blocked at once.
  p.printer.set((s) => ({ ...s, status: { ...s.status, print_stats: { state: 'printing' } } }))
  await vi.advanceTimersByTimeAsync(0)
  expect(p.count('GET /status') - start).toBe(3)
  stopSwitches()
  await vi.advanceTimersByTimeAsync(120_000)
  expect(p.count('GET /status') - start).toBe(3)

  const stopLive = p.vo.watchValveOil()
  await vi.advanceTimersByTimeAsync(60_000)
  expect(p.count('GET /status') - start).toBe(3 + 1 + 6)
  stopLive()
})

it('takes the status a settings change answers with instead of asking again', async () => {
  const p = await page()
  p.vo.startValveOilStatus()
  await vi.advanceTimersByTimeAsync(0)
  const stop = p.vo.watchValveOil()
  await vi.advanceTimersByTimeAsync(0)
  const gets = p.count('GET /status')
  await p.vo.setAutoUpdate(false)
  await vi.advanceTimersByTimeAsync(0)
  expect(p.count('POST /auto-update')).toBe(1)
  expect(p.count('GET /status')).toBe(gets)
  stop()
})

it('keeps the same status object while the answers stay the same', async () => {
  const p = await page()
  p.vo.startValveOilStatus()
  await vi.advanceTimersByTimeAsync(0)
  const first = p.vo.valveOil.get().status
  const stop = p.vo.watchValveOil()
  await vi.advanceTimersByTimeAsync(30_000)
  expect(p.count('GET /status')).toBeGreaterThan(2)
  expect(p.vo.valveOil.get().status).toBe(first)
  stop()
})

it('takes the clock from status answers, and reads it alone only when it is a minute old', async () => {
  const p = await page()
  const { startPrinterClock, printerClock } = await import('./printer-clock')
  p.vo.startValveOilStatus()
  startPrinterClock()
  await vi.advanceTimersByTimeAsync(0)
  expect(printerClock.get()?.country).toBe('DE')
  // The status answer at start carried the clock, so it isn't read alone.
  expect(p.count('GET /clock')).toBe(0)

  // While the Updates screen polls, the clock comes with each answer.
  const stop = p.vo.watchValveOil()
  await vi.advanceTimersByTimeAsync(300_000)
  expect(p.count('GET /clock')).toBe(0)
  stop()

  await vi.advanceTimersByTimeAsync(300_000)
  expect(p.count('GET /clock')).toBe(5)

  // Hidden, nothing is read; shown again within the minute, nothing either.
  p.setHidden(true)
  await vi.advanceTimersByTimeAsync(600_000)
  expect(p.count('GET /clock')).toBe(5)
  p.setHidden(false)
  await vi.advanceTimersByTimeAsync(0)
  expect(p.count('GET /clock')).toBe(6)
  p.setHidden(true)
  p.setHidden(false)
  await vi.advanceTimersByTimeAsync(0)
  expect(p.count('GET /clock')).toBe(6)
})

it('stops asking an older status service with no clock, also when the tab is shown again', async () => {
  const p = await page({ clock404: true })
  const { startPrinterClock } = await import('./printer-clock')
  startPrinterClock()
  await vi.advanceTimersByTimeAsync(0)
  expect(p.count('GET /clock')).toBe(1)
  for (let i = 0; i < 5; i++) {
    p.setHidden(true)
    await vi.advanceTimersByTimeAsync(120_000)
    p.setHidden(false)
    await vi.advanceTimersByTimeAsync(0)
  }
  await vi.advanceTimersByTimeAsync(600_000)
  expect(p.count('GET /clock')).toBe(1)
})

it('asks for the clock once a minute while the status service is down', async () => {
  const p = await page({ clockDown: true })
  const { startPrinterClock } = await import('./printer-clock')
  startPrinterClock()
  await vi.advanceTimersByTimeAsync(1000)
  expect(p.count('GET /clock')).toBe(1)
  await vi.advanceTimersByTimeAsync(180_000)
  expect(p.count('GET /clock')).toBe(4)
})
